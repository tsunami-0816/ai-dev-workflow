"""抖音适配器（T06 / D-19）。

只取公开字段（公开榜单/商城页：标题/价格/销量标签/店铺/URL）；需登录的条目 → **直接放弃并记 skip**，
不绕登录墙、不碰账号安全策略（合规红线）：
- 列表页：带 `data-login-required="1"` 或卡面文案含「登录后查看」的卡片逐个丢弃并计数（PageResult.skipped）；
- 页面整页变登录墙（无公开卡且出现登录墙信号）→ 整页跳过，记 DOUYIN_LOGIN_SKIP；
- 详情页需登录/被 302 登录拦截 → parse_detail 返回 None，fetch_detail 记 skip（不重试、不转 RPA 自动绕）。
MOCK_MODE=1 时 URL 指向本地 mock_site（mock 页走 items-data 通用解析）。
"""
from __future__ import annotations

from urllib.parse import quote

from parsel import Selector

from app.adapters.base import BaseAdapter
from app.config import log_event
from app.models import RawItem

# 登录墙信号（公开页出现任意一个 + 无可解析卡片 → 判整页需登录）
_LOGIN_WALL_MARKERS = ("登录后查看", "请先登录", "登录解锁", "登录后刷新", "passport.douyin")


def _is_login_wall_text(text: str) -> bool:
    return any(m in text for m in _LOGIN_WALL_MARKERS)


class DouyinAdapter(BaseAdapter):
    platform = "douyin"
    real_domain = "haohuo.jinritemai.com"
    mobile = True

    def list_url(self, keyword: str, page: int) -> str:
        if self._is_mock_base():
            return f"{self.base_url()}/list?platform=douyin&keyword={quote(keyword)}&page={page}"
        return f"https://haohuo.jinritemai.com/views/search?keyword={quote(keyword)}&page={page}"

    def detail_url(self, sku_or_url: str) -> str:
        if sku_or_url.startswith("http://") or sku_or_url.startswith("https://"):
            return sku_or_url
        if self._is_mock_base():
            return f"{self.base_url()}/detail?platform=douyin&sku={quote(sku_or_url)}"
        return f"https://haohuo.jinritemai.com/views/product/item2?id={quote(sku_or_url)}"

    # ------------------------------------------------------------ 解析（需登录条目 → skip）
    def parse_list(self, html: str) -> list[RawItem]:
        self.last_skipped = 0
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic
        sel = Selector(html)
        cards = sel.css("div.goods-card")
        out: list[RawItem] = []
        skipped = 0
        for node in cards:
            sku = (node.attrib.get("data-goods-id") or "").strip()
            if not sku:
                continue
            card_html = node.get() or ""
            if node.attrib.get("data-login-required") == "1" or "登录后查看" in card_html:
                skipped += 1  # 需登录 → 放弃该条记 skip，不绕登录墙
                continue
            title = (node.css("div.goods-title::text").get()
                     or node.css("div.goods-title::attr(title)").get() or "").strip()
            price = (node.css("span.goods-price::text").get() or "").strip()
            sales = (node.css("span.goods-sales::text").get() or "").strip()
            shop = (node.css("div.shop-name::text").get() or "").strip()
            href = (node.css("a::attr(href)").get() or "").strip()
            if href.startswith("//"):
                href = "https:" + href
            if not title:
                skipped += 1
                continue
            out.append(self.normalize({"sku_id": sku, "title": title, "price": price,
                                       "sales": sales, "shop": shop,
                                       "url": href or self.detail_url(sku)}))
        if cards and skipped:
            self.last_skipped = skipped
            log_event("collect", level="info", event="DOUYIN_LOGIN_SKIP", platform=self.platform,
                      where="list", skipped=skipped, parsed=len(out),
                      hint="需登录条目已放弃并记 skip（不绕登录墙，D-19）")
        if not cards and _is_login_wall_text(html):
            self.last_skipped = 1
            log_event("collect", level="warn", event="DOUYIN_LOGIN_SKIP", platform=self.platform,
                      where="list", skipped=1, parsed=0, hint="整页为登录墙 → 跳过该页，不绕登录墙（D-19）")
        return out

    def parse_detail(self, html: str) -> RawItem | None:
        generic = self._parse_embedded_json(html)
        if generic is not None:
            return generic[0] if generic else None
        if _is_login_wall_text(html) and not Selector(html).css("div.goods-detail[data-goods-id]"):
            self.last_skipped += 1
            return None
        sel = Selector(html)
        sku = (sel.css("div.goods-detail::attr(data-goods-id)").get() or "").strip()
        title = (sel.css("div.goods-detail h1::text").get()
                 or sel.css("h1.goods-title::text").get() or "").strip()
        if not sku or not title:
            return None
        price = (sel.css("span.goods-price::text").get() or "").strip()
        sales = (sel.css("span.goods-sales::text").get() or "").strip()
        shop = (sel.css("div.shop-name::text").get() or "").strip()
        return self.normalize({"sku_id": sku, "title": title, "price": price,
                               "sales": sales, "shop": shop, "url": self.detail_url(sku)})

    async def fetch_detail(self, sku_or_url: str) -> RawItem | None:
        self.last_skipped = 0
        item = await super().fetch_detail(sku_or_url)
        if item is None:
            self.last_skipped += 1
            log_event("collect", level="warn", event="DOUYIN_LOGIN_SKIP", platform=self.platform,
                      where="detail", sku=str(sku_or_url)[:64], skipped=self.last_skipped,
                      hint="详情页需登录/不可见 → 放弃该条并记 skip，不绕登录墙（D-19）")
        return item

    def normalize(self, raw: dict) -> RawItem:
        raw = dict(raw)
        raw["price"] = str(raw.get("price", "") or "").replace("￥", "¥").strip()
        return super().normalize(raw)