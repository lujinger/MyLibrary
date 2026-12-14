
# D:\project\Python\MyLibrary\app\views\notification.py
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models.notification import Notification
from app.serializers.notification import NotificationListOutSerializer
from app.utils import parse_page, sync_overdue_notifications

class NotificationListView(APIView):
    """收件箱列表（查询时惰性同步逾期提醒）"""

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationListOutSerializer

    @extend_schema(
        summary="收件箱列表",
        description="返回当前用户的通知；unread=true 只返回未读。查询时惰性生成逾期提醒（docs/09 §5）。unread_count 永远是全量未读数，不受过滤影响。",
        parameters=[
            OpenApiParameter(name='unread', description='true 只返回未读，缺省全部', required=False, type=str),
            OpenApiParameter(name='page', description='页码，默认1', required=False, type=int),
            OpenApiParameter(name='page_size', description='每页数量，默认10，最大50', required=False, type=int),
        ],
        responses=NotificationListOutSerializer,
    )
    def get(self, request):
        page, page_size = parse_page(request)
        if page is None:
            return Response({'detail': 'page 和 page_size 参数必须是正整数'}, status=status.HTTP_400_BAD_REQUEST)

        # 惰性同步逾期提醒：收件箱被查看的瞬间生成，无定时任务（docs/09 §5.3）
        sync_overdue_notifications(request.user)

        queryset = Notification.objects.filter(recipient=request.user)
        if request.query_params.get('unread') == 'true':
            queryset = queryset.filter(is_read=False)
        result = {
            'total': queryset.count(),
            'page': page,
            'page_size': page_size,
            # 全量未读数独立统计，不随 unread 过滤变化
            'unread_count': Notification.objects.filter(recipient=request.user, is_read=False).count(),
            'items': queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(NotificationListOutSerializer(result).data, status=status.HTTP_200_OK)

class NotificationReadView(APIView):
    """单条已读（仅收件人；幂等）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="标记通知已读", request=None, responses=None)
    def patch(self, request, notification_id: int):
        # recipient=me 归属条件：不存在 / 他人通知 → 404（IDOR 防线）
        notification = get_object_or_404(
            Notification, notification_id=notification_id, recipient=request.user,
        )
        # 幂等：已读再标仍 200；唯一可变字段就是 is_read
        notification.is_read = True
        notification.save(update_fields=['is_read'])
        unread_count = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response({'unread_count': unread_count}, status=status.HTTP_200_OK)

class NotificationReadAllView(APIView):
    """全部已读"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="全部标记已读", request=None, responses=None)
    def post(self, request):
        Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
        return Response({'unread_count': 0}, status=status.HTTP_200_OK)
