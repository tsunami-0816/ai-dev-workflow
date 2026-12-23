"""京东适配器（T06 / D-16）。

真实模式：search.jd.com 搜索页（`li.gl-item[data-sku]` 商品卡）+ 内嵌价格 JSON 取价；
内嵌 JSON 缺失（页面改版）→ 回退 parsel 选择器 / `i[data-price]` 属性，价格「面议」→ None 交 L5。
MOCK_MODE=1 时 URL 指向本地 mock_site——同一套 L2 链路（令牌桶/UA/观测），
换真站点只改 base_url 判定，下游不动（L10 / Mock 红线）。
"""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from parsel import Selector

from app.adapters.base import BaseAdapter, FetchContext
from app.config import log_event
from app.models import RawItem

# 京东内嵌价格 JSON：<script id="jd-price-data" type="application/json">{"sku":"¥12.90"}</script>
# 或旧版 pageConfig 形态 window.pageData = {"prices": {"sku": 12.9}}；两者都是 sku→价格映射
_PRICE_JSON_RE = re.compile(
    r'<script[^>]*id=["\']jd-price-data["\'][^>]*>(.*?)</script>', re.S | re.I
)
_PAGE_DATA_RE = re.compile(r'window\.pageData\s*=\s*(\{.*?\})\s*;\s*</script>', re.S)


def _clean_price_text(text: str) -> str:
    """京东价格串归一：全角 ￥→¥、区间价输出原串（parse_price 取首价）、面议原样保留交 L5 判 None。"""
    return str(text or "").replace("￥", "¥").strip()


class JdAdapter(BaseAdapter):
    platform = "jd"
    real_domain = "search.jd.com"

    def list_url(self, keyword: str, page: int) -> str:
        if self._is_mock_base():
            return f"{self.base_url()}/list?platform=jd&keyword={quote(keyword)}&page={page}"
        return f"https://search.jd.com/Search?keyword={quote(keyword)}&page={2 * page - 1}"

    def detail_url(self, sku_or_url: str) -> str:
        if sku_or_url.startswith("http://") or sku_or_url.startswith("https://"):
            return sku_or_url
        if self._is_mock_base():
            return f"{self.base_url()}/detail?platform=jd&sku={quote(sku_or_url)}"
        return f"https://item.jd.com/{quote(sku_or_url)}.html"

    # ------------------------------------------------------------ 解析
    def parse_list(self, html: str) -> list[RawItem]:
        self.last_skipped = 0
        # mock / 通用内嵌 items-data 与真实站点同构时直接复用基类
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic
        price_map = self._parse_price_json(html)
        if not price_map:
            log_event("collect", level="warn", event="JD_PRICE_JSON_MISSING", platform=self.platform,
                      hint="列表页未找到内嵌价格 JSON，回退 parsel 选择器取价（D-16 兜底）")
        sel = Selector(html)
        out: list[RawItem] = []
        for node in sel.css("li.gl-item[data-sku]"):
            sku = (node.attrib.get("data-sku") or "").strip()
            if not sku:
                continue
            title = (node.css("div.p-name a::attr(title)").get()
                     or node.css("div.p-name em::text").get() or "").strip()
            # 取价优先级：内嵌 JSON → i[data-price] 属性 → p-price 文本（页面改版兜底）
            price_text = price_map.get(sku) or ""
            if not price_text:
                price_text = (node.css("div.p-price i::attr(data-price)").get()
                              or node.css("div.p-price i::text").get()
                              or node.css("div.p-price strong::text").get() or "").strip()
            sales = (node.css("div.p-commit strong::text").get() or "").strip()
            shop = (node.css("div.p-shop a::text").get()
                    or node.css("div.p-shop span::text").get() or "").strip()
            href = (node.css("div.p-name a::attr(href)").get() or "").strip()
            if href.startswith("//"):
                href = "https:" + href
            out.append(self.normalize({
                "sku_id": sku, "title": title, "price": price_text,
                "sales": sales, "shop": shop,
                "url": href or f"https://item.jd.com/{sku}.html",
            }))
        return out

    def parse_detail(self, html: str) -> RawItem | None:
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic[0] if generic else None
        sel = Selector(html)
        sku = (sel.css("div.sku-name::attr(data-sku)").get()
               or sel.css("div#detail::attr(data-sku)").get()
               or sel.css("input#skuId::attr(value)").get() or "").strip()
        title = (sel.css("div.sku-name::text").get()
                 or sel.css("div.itemInfo-wrap h1::text").get() or "").strip()
        if not sku or not title:
            return None
        price_text = (sel.css("span.price::text").get()
                      or sel.css("span.p-price::text").get()
                      or sel.css("em#jd-price::text").get() or "").strip()
        sales = (sel.css("div#comment-count::text").get()
                 or sel.css("div.comment-count::text").get() or "").strip()
        shop = (sel.css("div#popbox a::text").get()
                or sel.css("div.J-hove-wrap a::text").get() or "").strip()
        return self.normalize({"sku_id": sku, "title": title, "price": price_text,
                               "sales": sales, "shop": shop, "url": self.detail_url(sku)})

    def _parse_price_json(self, html: str) -> dict[str, str]:
        """解析京东列表页内嵌价格 JSON → {sku: 价格原文}；缺失/坏 JSON → {}（回退 DOM 选择器）。"""
        raw = None
        m = _PRICE_JSON_RE.search(html)
        if m:
            raw = m.group(1)
        else:
            m2 = _PAGE_DATA_RE.search(html)
            if m2:
                raw = m2.group(1)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
        if not isinstance(data, dict):
            return {}
        mapping = data.get("prices") if isinstance(data.get("prices"), dict) else data
        out: dict[str, str] = {}
        for sku, val in mapping.items():
            if isinstance(val, (int, float, str)):
                out[str(sku)] = _clean_price_text(str(val))
            elif isinstance(val, dict) and val.get("price") is not None:
                out[str(sku)] = _clean_price_text(str(val["price"]))
        return out

    def normalize(self, raw: dict) -> RawItem:
        raw = dict(raw)
        raw["price"] = _clean_price_text(raw.get("price", ""))
        return super().normalize(raw)