"""拼多多适配器（T06 / D-18）。

真实模式：mobile.yangkeduo.com 移动端页面（ua_pool 按 platform=pdd 自动切窄屏 UA，
与目标页面指纹一致；`blocked_retries=3`：窄屏 UA 被识别 → 退避重试 3 次后记 blocked）。
解析：移动端页面内嵌 `window.rawData = {...}` JSON（goodsList → 8 字段），缺失时回退 CSS 选择器。
MOCK_MODE=1 时 URL 指向本地 mock_site（mock 页同构 items-data，走通用解析）。
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from parsel import Selector

from app.adapters.base import BaseAdapter
from app.config import log_event
from app.models import RawItem

_RAW_DATA_RE = re.compile(r'window\.rawData\s*=\s*(\{.*?\})\s*;\s*</script>', re.S)


def _price_text(val) -> str:
    """拼多多价格字段 → 价格文本：数字无币符补 ¥；字符串原样（'面议' 交 L5 判 None）。"""
    if val is None:
        return ""
    if isinstance(val, (int, float)):
        return f"¥{val}"
    s = str(val).strip()
    if s and s.replace(".", "", 1).isdigit():
        return f"¥{s}"
    return s


class PddAdapter(BaseAdapter):
    platform = "pdd"
    real_domain = "mobile.yangkeduo.com"
    mobile = True
    # D-18：窄屏 UA 被识别 → 退避重试 3 次（MAX_RETRIES）后记 blocked
    blocked_retries = 3

    def list_url(self, keyword: str, page: int) -> str:
        if self._is_mock_base():
            return f"{self.base_url()}/list?platform=pdd&keyword={quote(keyword)}&page={page}"
        return f"https://mobile.yangkeduo.com/search_result.html?search_key={quote(keyword)}&page={page}"

    def detail_url(self, sku_or_url: str) -> str:
        if sku_or_url.startswith("http://") or sku_or_url.startswith("https://"):
            return sku_or_url
        if self._is_mock_base():
            return f"{self.base_url()}/detail?platform=pdd&sku={quote(sku_or_url)}"
        return f"https://mobile.yangkeduo.com/goods.html?goods_id={quote(sku_or_url)}"

    # ------------------------------------------------------------ 解析
    def parse_list(self, html: str) -> list[RawItem]:
        self.last_skipped = 0
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic
        goods = self._parse_raw_data(html)
        if goods is not None:
            return [it for it in (self._goods_to_item(g) for g in goods) if it is not None]
        log_event("collect", level="warn", event="PDD_RAWDATA_MISSING", platform=self.platform,
                  hint="移动端页面未找到 window.rawData，回退 CSS 选择器（D-18 兜底）")
        return self._parse_css_list(html)

    def parse_detail(self, html: str) -> RawItem | None:
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic[0] if generic else None
        goods = self._parse_raw_data(html)
        if goods:
            for g in goods:
                it = self._goods_to_item(g)
                if it is not None:
                    return it
        sel = Selector(html)
        sku = (sel.css("div.goods-name::attr(data-goods-id)").get()
               or sel.css("input#goods_id::attr(value)").get() or "").strip()
        title = (sel.css("div.goods-name::text").get()
                 or sel.css("h1.goods-title::text").get() or "").strip()
        if not sku or not title:
            return None
        price = (sel.css("span.goods-price::text").get()
                 or sel.css("div.goods-price::text").get() or "").strip()
        sales = (sel.css("span.goods-sales::text").get()
                 or sel.css("div.goods-sales::text").get() or "").strip()
        shop = (sel.css("a.mall-name::text").get()
                or sel.css("div.mall-name::text").get() or "").strip()
        return self.normalize({"sku_id": sku, "title": title, "price": price,
                               "sales": sales, "shop": shop, "url": self.detail_url(sku)})

    def _parse_raw_data(self, html: str) -> list[dict] | None:
        """解析 `window.rawData` JSON → goodsList（PDD 移动端内嵌数据）；未找到/坏 JSON → None。"""
        m = _RAW_DATA_RE.search(html)
        if not m:
            return None
        try:
            data = json.loads(m.group(1))
        except (json.JSONDecodeError, TypeError):
            return None
        if not isinstance(data, dict):
            return None
        goods: list[dict] = []
        for store in data.get("stores") or data.get("storeList") or []:
            if isinstance(store, dict):
                goods.extend(store.get("goodsList") or store.get("goods_list") or [])
        if not goods:
            goods = data.get("goodsList") or data.get("goods_list") or []
        if not goods and (data.get("goodsName") or data.get("goodsID")):
            goods = [data]  # 详情页 rawData 直接是单个 goods 对象
        return [g for g in goods if isinstance(g, dict)]

    def _goods_to_item(self, g: dict) -> RawItem | None:
        sku = str(g.get("goodsID") or g.get("goodsId") or g.get("goods_id") or "").strip()
        title = str(g.get("goodsName") or g.get("goods_name") or g.get("title") or "").strip()
        if not sku or not title:
            return None
        price = _price_text(
            g.get("price") if g.get("price") is not None
            else g.get("minNormalPrice", g.get("min_normal_price", g.get("groupPrice")))
        )
        sales = str(g.get("salesTip") or g.get("sales_tip") or g.get("sales") or "").strip()
        shop = str(g.get("mallName") or g.get("mall_name") or g.get("storeName") or "").strip()
        url = str(g.get("linkUrl") or g.get("link_url") or self.detail_url(sku))
        if url.startswith("/"):
            url = self.base_url() + url if self._is_mock_base() else "https://mobile.yangkeduo.com" + url
        return self.normalize({"sku_id": sku, "title": title, "price": price,
                               "sales": sales, "shop": shop, "url": url})

    def _parse_css_list(self, html: str) -> list[RawItem]:
        sel = Selector(html)
        out: list[RawItem] = []
        for node in sel.css("div.goods-item[data-goods-id]"):
            sku = (node.attrib.get("data-goods-id") or "").strip()
            title = (node.css("div.goods-name::text").get() or "").strip()
            if not sku or not title:
                continue
            price = (node.css("span.goods-price::text").get() or "").strip()
            sales = (node.css("span.goods-sales::text").get() or "").strip()
            shop = (node.css("div.mall-name::text").get() or "").strip()
            href = (node.css("a::attr(href)").get() or "").strip()
            out.append(self.normalize({"sku_id": sku, "title": title, "price": price,
                                       "sales": sales, "shop": shop,
                                       "url": href or f"https://mobile.yangkeduo.com/goods.html?goods_id={sku}"}))
        return out

    def normalize(self, raw: dict) -> RawItem:
        raw = dict(raw)
        raw["price"] = _price_text(raw.get("price"))
        return super().normalize(raw)