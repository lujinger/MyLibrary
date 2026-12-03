from django.utils import timezone
from rest_framework import serializers

from app.models.borrow_request import BorrowRequest

class BorrowRequestCreateSerializer(serializers.ModelSerializer):
    """发起申请：book_id 收进白名单以生成正确的 OpenAPI 文档，并获得整数校验"""

    # write_only：只用于入参与文档，不出现在响应里
    book_id = serializers.IntegerField(write_only=True)

    class Meta:
        model = BorrowRequest
        fields = ['book_id', 'due_date', 'message']

    def validate_due_date(self, value):
        if value and value < timezone.localdate():
            raise serializers.ValidationError("期望归还日期不能早于今天")
        return value

class BorrowRequestRejectSerializer(serializers.Serializer):
    """拒绝申请入参：reject_reason 可选"""
    reject_reason = serializers.CharField(max_length=200, required=False, allow_blank=True)

class BorrowRequestOutSerializer(serializers.ModelSerializer):
    book_name = serializers.CharField(source='book.book_name', read_only=True)
    requester_name = serializers.CharField(source='requester.username', read_only=True)
    decided_by_name = serializers.CharField(source='decided_by.username', read_only=True, default=None)

    class Meta:
        model = BorrowRequest
        fields = [
            'request_id', 'book', 'book_name', 'requester', 'requester_name',
            'due_date', 'message', 'status', 'decided_at', 'decided_by',
            'decided_by_name', 'reject_reason', 'created_at',
        ]

class BorrowRequestListOutSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    items = BorrowRequestOutSerializer(many=True)
