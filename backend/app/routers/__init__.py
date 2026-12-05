"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, warehouse_admission

# 仓储准入预核的具体路径必须先于通用 /{module}/{entry_id} 路由注册
ROUTERS = [warehouse_admission, resource]
