from rest_framework import serializers

from app.models.friend import FriendRequest

class FriendRequestCreateSerializer(serializers.ModelSerializer):
    """发起好友请求：addressee_id 进白名单以生成正确的 OpenAPI 文档并获得整数校验。

    继承 ModelSerializer 而非 Serializer：视图调用 serializer.save(requester=..., addressee=...)
    时依赖自动生成的 create()；若继承 Serializer 且未定义 create()，save() 会抛 NotImplementedError。
    与 BorrowRequestCreateSerializer 模式保持一致。"""

    # write_only：只用于入参与文档，不出现在响应里
    addressee_id = serializers.IntegerField(write_only=True)

    class Meta:
        model = FriendRequest
        fields = ["addressee_id", "message"]

class FriendRequestRejectSerializer(serializers.Serializer):
    """拒绝好友请求入参：reject_reason 可选（与借阅申请拒绝统一交互）"""
    reject_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)

class FriendRequestOutSerializer(serializers.ModelSerializer):
    requester_name = serializers.CharField(source="requester.username", read_only=True)
    addressee_name = serializers.CharField(source="addressee.username", read_only=True)

    class Meta:
        model = FriendRequest
        fields = [
            "request_id", "requester", "requester_name",
            "addressee", "addressee_name",
            "message", "reject_reason", "status", "decided_at", "created_at",
        ]

class FriendRequestListOutSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    items = FriendRequestOutSerializer(many=True)

class FriendOutSerializer(serializers.Serializer):
    """好友列表项"""
    user_id = serializers.IntegerField()
    username = serializers.CharField()
    avatar_url = serializers.CharField()

class FriendListOutSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    items = FriendOutSerializer(many=True)