from rest_framework import serializers

class StatsOverviewOutSerializer(serializers.Serializer):
    """概览统计出参：藏书/借阅/好友/待办计数，全部按当前用户隔离"""

    book_total = serializers.IntegerField()
    book_borrowed = serializers.IntegerField()
    lending_active = serializers.IntegerField()
    lending_returned = serializers.IntegerField()
    borrowing_active = serializers.IntegerField()
    friend_count = serializers.IntegerField()
    pending_friend_request = serializers.IntegerField()
    pending_borrow_request = serializers.IntegerField()
