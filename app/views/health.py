# D:\project\Python\MyLibrary\app\views\health.py
from django.db import connection
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

@extend_schema(exclude=True)  # 健康检查不进 OpenAPI 文档，消除 W002 警告
class HealthView(APIView):
    """免认证健康检查：部署平台探活 / 负载均衡 / 监控用（docs 之外的运维接口）。

    - 服务存活 + 数据库连通 → 200
    - 数据库异常 → 503（平台据此判定 unhealthy 并重启）
    不走全局 JWT 认证，否则探活请求会被 401 拦截导致部署失败。"""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        db_ok = True
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
        except Exception:
            db_ok = False
        payload = {
            "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "error",
        }
        return Response(
            payload,
            status=status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE,
        )