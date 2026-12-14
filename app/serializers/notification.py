
# D:\project\Python\MyLibrary\app\serializers\notification.py
from rest_framework import serializers

from app.models.notification import Notification

class NotificationOutSerializer(serializers.ModelSerializer):
    """通知出参：content 是生成时的快照文案，读时零反查"""

    class Meta:
        model = Notification
        fields = [
            'notification_id',
            'notification_type',
            'content',
            'target_type',
            'target_id',
            'is_read',
            'created_at',
        ]
        read_only_fields = fields

class NotificationListOutSerializer(serializers.Serializer):
    """收件箱分页响应结构，同时用于运行时输出和 swagger 文档

    unread_count 是全量未读数（不受 unread 过滤影响），客户端红点轮询只需调本接口"""

    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    unread_count = serializers.IntegerField()
    items = NotificationOutSerializer(many=True)
