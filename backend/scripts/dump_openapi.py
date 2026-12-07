"""导出后端 OpenAPI 契约快照（TD-06，M2-D 2026-12-07）。

用法：cd backend && python scripts/dump_openapi.py

产物：`frontend/src/types/generated/openapi.json`（契约快照，入库留档，
便于 diff 审查接口变化）。前端 `npm run api-types` 消费它生成 TS 类型。

只调用 `app.openapi()`——不触发 lifespan、不建库、不需要 DATABASE_PATH，
任何一台干净机器上都能跑。`app` 的 import 会加载各路由模块，但这正是
快照要覆盖的范围。
"""

import json
import sys
from pathlib import Path

# 直接 `python scripts/dump_openapi.py` 时 sys.path[0] 是 scripts/ 而非 backend/
BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

OUT = BACKEND.parent / "frontend" / "src" / "types" / "generated" / "openapi.json"


def main() -> int:
    from app.main import app

    schema = app.openapi()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(schema, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    paths = len(schema.get("paths") or {})
    schemas = len((schema.get("components") or {}).get("schemas") or {})
    print(f"openapi.json 已导出：{paths} 个路径 / {schemas} 个组件 → {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())