from rest_framework import serializers

from app.models.book import Book

class BookCreateSerializer(serializers.ModelSerializer):
    """新增图书入参"""

    class Meta:
        model = Book
        fields = [
            'book_name',
            'author',
            'publisher',
            'description',
            'cover_url',
            'isbn',
            'permission'
        ]

class BookUpdateSerializer(serializers.ModelSerializer):
    """更新图书入参，PUT 全量更新 / PATCH 部分更新。

    v0.4.0 起 borrow_status 只读（由借阅记录派生），不再出现在可写字段中；
    客户端传入会被静默忽略，返回 200。"""

    class Meta:
        model = Book
        fields = [
            'book_name',
            'author',
            'publisher',
            'description',
            'cover_url',
            'isbn',
            'permission',
        ]

class BookOutSerializer(serializers.ModelSerializer):
    """图书出参。

    borrow_status 不再是模型字段，由未归还的借阅记录派生：
    - 列表接口通过 with_active_borrow 注解预取 active_borrow_exists，零 N+1；
    - 单对象接口（详情/写回）无注解时回退一次 exists()，可接受。"""

    borrow_status = serializers.SerializerMethodField()

    class Meta:
        model = Book
        fields = [
            'book_id',
            'book_name',
            'author',
            'publisher',
            'description',
            'cover_url',
            'isbn',
            'permission',
            'borrow_status',
            'view_count',
            'library_id',
            'created_at',
            'updated_at'
        ]
        read_only_fields = fields

    def get_borrow_status(self, obj):
        active = getattr(obj, "active_borrow_exists", None)
        if active is None:
            active = obj.borrow_records.filter(return_date__isnull=True).exists()
        return "borrowed" if active else "available"

class BookListOutSerializer(serializers.Serializer):
    """图书分页列表响应结构，同时用于运行时输出和 swagger 文档"""

    total = serializers.IntegerField()
    page = serializers.IntegerField()
    page_size = serializers.IntegerField()
    items = BookOutSerializer(many=True)