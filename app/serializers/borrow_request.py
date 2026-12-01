from django.utils import timezone
from rest_framework import serializers

from app.models.borrow_request import BorrowRequest

class BorrowRequestCreateSerializer(serializers.ModelSerializer):
    """发起申请：book_id 由视图从原始请求数据读取，不进白名单"""

    class Meta:
        model = BorrowRequest
        fields = ['due_date', 'message']

    def validate_due_date(self, value):
        if value and value < timezone.localdate():
            raise serializers.ValidationError("期望归还日期不能早于今天")
        return value

class BorrowRequestOutSerializer(serializers.ModelSerializer):
    book_name = serializers.CharField(source='book.book_name', read_only=True)
    requester_name = serializers.CharField(source='requester.username', read_only=True)

    class Meta:
        model = BorrowRequest
        fields = ['request_id', 'book', 'book_name', 'requester', 'requester_name',
                  'due_date', 'message', 'status', 'decided_at', 'created_at',
                  ]

class BorrowRequestListOutSerializer(serializers.Serializer):
    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    items = BorrowRequestOutSerializer(many=True)
