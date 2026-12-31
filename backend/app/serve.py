"""生产容器入口（M5-B）：用 Settings.trusted_proxy_ips 驱动 uvicorn 代理头信任链。

为什么不用裸 `uvicorn app.main:app`：uvicorn 的 forwarded-allow-ips 默认只信任
127.0.0.1；生产链路里直连 backend 的是 compose 网络内的 nginx（172.28.0.x），
会被判为不可信代理 → X-Forwarded-For 被忽略、request.client.host 退化成 nginx
容器 IP（TD-39：`visitor_hash` 当日去重失效/误并）。

单源：信任列表只读 Settings.trusted_proxy_ips（TRUSTED_PROXY_IPS，与 .env 对账
同源），支持 IP / CIDR / 逗号分隔 / "*"（uvicorn 0.54 `_TrustedHosts` 原生支持
CIDR，按 XFF 链从右向左剥离可信 hops 取真实客户端 IP）。空串 = 不信任任何代理头
（默认，防直连伪造 XFF）。
"""

import uvicorn

from app.core.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8000,
        proxy_headers=True,
        forwarded_allow_ips=settings.trusted_proxy_ips.strip(),
        # M5-E：访问日志以反代（nginx JSON）+ 应用 workai.access 为准，关掉 uvicorn 自带的
        # 重复访问行（它不带 request_id，只会把容器日志撑成两倍且难以串链）
        access_log=False,
    )


if __name__ == "__main__":
    main()
