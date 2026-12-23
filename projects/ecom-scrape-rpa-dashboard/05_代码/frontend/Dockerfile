# ecom-scrape-rpa-dashboard 前端镜像（nginx 静态托管 dist + /api 反代 api:8094，T28 / D-78）
# dist 由 `npm run build` 生成后随构建上下文打进镜像（nginx.conf 在仓库里，构建时覆盖默认站点配置）
FROM nginx:1.27-alpine

ENV TZ=Asia/Shanghai

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY dist /usr/share/nginx/html

# 去掉镜像默认自带的 index 说明页，避免误以为站点没替换
RUN rm -f /usr/share/nginx/html/index.html.orig

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=4s --start-period=5s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1/"]

CMD ["nginx", "-g", "daemon off;"]