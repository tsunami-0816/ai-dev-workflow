"""天猫适配器（T06 / D-17）。

真实模式：
- 列表页 `list.tmall.com/search_product.htm`（`div.product[data-id]` 商品卡，无需 Cookie）；
- 详情页 `detail.tmall.com/item.htm?id=` 是 **Cookie 态** 页面：从 cookie_pool 取 Cookie；
  无 Cookie / Cookie 失效（302→登录）→ 记日志明示并 **降级列表页** 解析同 sku（列表页/RPA 兜底）。
MOCK_MODE=1 时 URL 指向本地 mock_site（mock 详情页与列表页同构，走 items-data 通用解析）。
"""
from __future__ import annotations

from urllib.parse import parse_qs, quote, urlsplit

from parsel import Selector

from app.adapters.base import BaseAdapter
from app.config import log_event, load_targets
from app.models import RawItem


def _sku_from_url(url: str) -> str:
    """从 detail.tmall.com/item.htm?id=xxx 取 sku；mock 链接 ?platform=tmall&sku=xxx 取 sku。"""
    q = parse_qs(urlsplit(url).query)
    return (q.get("id") or q.get("sku") or [""])[0].strip()


class TmallAdapter(BaseAdapter):
    platform = "tmall"
    real_domain = "list.tmall.com"
    # D-17：详情页失效降级到列表页后命中的事件标记（供测试/运维检索）
    degraded_to_list = False

    def list_url(self, keyword: str, page: int) -> str:
        if self._is_mock_base():
            return f"{self.base_url()}/list?platform=tmall&keyword={quote(keyword)}&page={page}"
        return f"https://list.tmall.com/search_product.htm?q={quote(keyword)}&page={page}"

    def detail_url(self, sku_or_url: str) -> str:
        if sku_or_url.startswith("http://") or sku_or_url.startswith("https://"):
            return sku_or_url
        if self._is_mock_base():
            return f"{self.base_url()}/detail?platform=tmall&sku={quote(sku_or_url)}"
        return f"https://detail.tmall.com/item.htm?id={quote(sku_or_url)}"

    # ------------------------------------------------------------ Cookie 态详情 + 失效降级
    async def fetch_detail(self, sku_or_url: str) -> RawItem | None:
        from app.antibot import cookie_pool

        cookie, state = cookie_pool.acquire(self.platform)
        if state != "ok":
            # 无 Cookie 明示（不静默）：仍尝试无 Cookie 路径，mock 模式下 mock_site 可直接返回
            log_event("collect", level="warn", event="TMALL_NO_COOKIE", platform=self.platform,
                      cookie_state=state, sku=sku_or_url,
                      hint="无可用 Cookie，详情页走无 Cookie 路径；失败将降级列表页/RPA")
        item = await super().fetch_detail(sku_or_url)
        if item is not None:
            return item
        # 详情不可用（302 登录墙已由 request() 标记 invalid / 风控 / 空页）→ 降级列表页解析同 sku
        sku = _sku_from_url(sku_or_url) or sku_or_url
        self.degraded_to_list = True
        log_event("collect", level="warn", event="TMALL_DETAIL_DEGRADE_LIST", platform=self.platform,
                  sku=sku, cookie_state=cookie_pool.acquire(self.platform)[1],
                  hint="详情页不可用（Cookie 失效或风控），降级列表页按同 sku 兜底；仍无则交 RPA 低频补采")
        return await self._fallback_from_list(sku)

    async def _fallback_from_list(self, sku: str) -> RawItem | None:
        targets = load_targets()
        tp = next((t for t in targets.platforms if t.platform == self.platform), None)
        keyword = tp.keywords[0] if tp and tp.keywords else sku
        res = await self.fetch_list(keyword, 1)
        for it in res.items:
            if it.sku_id == sku:
                return it
        return None

    # ------------------------------------------------------------ 解析
    def parse_list(self, html: str) -> list[RawItem]:
        self.last_skipped = 0
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic
        sel = Selector(html)
        out: list[RawItem] = []
        for node in sel.css("div.product[data-id]"):
            sku = (node.attrib.get("data-id") or "").strip()
            if not sku:
                continue
            title = (node.css("p.productTitle a::attr(title)").get()
                     or node.css("p.productTitle a::text").get()
                     or node.css("p.productTitle::text").get() or "").strip()
            price = (node.css("p.productPrice em::attr(title)").get()
                     or node.css("p.productPrice em::text").get() or "").strip()
            sales = (node.css("p.productStatus span::text").get()
                     or node.css("span.productStatus::text").get() or "").strip()
            shop = (node.css("p.productShop a::text").get()
                    or node.css("div.productShop a::text").get() or "").strip()
            href = (node.css("p.productTitle a::attr(href)").get() or "").strip()
            if href.startswith("//"):
                href = "https:" + href
            out.append(self.normalize({"sku_id": sku, "title": title, "price": price,
                                       "sales": sales, "shop": shop,
                                       "url": href or f"https://detail.tmall.com/item.htm?id={sku}"}))
        return out

    def parse_detail(self, html: str) -> RawItem | None:
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic[0] if generic else None
        sel = Selector(html)
        sku = _sku_from_url(sel.css('link[rel="canonical"]::attr(href)').get() or "")
        sku = sku or (sel.css("div#J_Detail::attr(data-id)").get() or "").strip()
        title = (sel.css("h1[data-title]::attr(data-title)").get()
                 or sel.css("div.tb-property h1::text").get()
                 or sel.css("h1.tb-main-title::text").get() or "").strip()
        if not sku or not title:
            return None
        price = (sel.css("em.tm-price::text").get()
                 or sel.css("span.tb-rmb-num::text").get()
                 or sel.css("div.tm-prom-info em::text").get() or "").strip()
        sales = (sel.css("span.tm-ind-sellCount::text").get()
                 or sel.css("div.tm-ind-sellCount::text").get() or "").strip()
        shop = (sel.css("div.shop-name a::text").get()
                or sel.css("a.tb-shop-name::text").get() or "").strip()
        return self.normalize({"sku_id": sku, "title": title, "price": price,
                               "sales": sales, "shop": shop, "url": self.detail_url(sku)})

    def normalize(self, raw: dict) -> RawItem:
        raw = dict(raw)
        raw["price"] = str(raw.get("price", "") or "").replace("￥", "¥").strip()
        return super().normalize(raw)