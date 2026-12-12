from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models.book import Book
from app.models.borrow import BorrowRecord
from app.serializers.borrow import (
    BorrowCreateSerializer,
    BorrowOutSerializer,
    BorrowListOutSerializer,
)
from app.utils import order_with_tiebreaker

class BorrowListCreateView(APIView):
    """借阅记录列表 + 借出图书"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="查询借阅记录列表",
        description="scope=outgoing（默认）=我的书被借出的记录；scope=incoming=我借入的记录。可按状态过滤与排序。",
        parameters=[
            OpenApiParameter(name="scope", description="outgoing=我借出的（默认）/ incoming=我借入的", required=False, type=str),
            OpenApiParameter(name="status", description="borrowing=借出中 / returned=已归还，不传返回全部", required=False, type=str),
            OpenApiParameter(name="ordering", description="排序：borrow_date/return_date，前缀 - 降序", required=False, type=str),
            OpenApiParameter(name="page", description="页码，默认1", required=False, type=int),
            OpenApiParameter(name="page_size", description="每页数量，默认10，最大50", required=False, type=int),
        ],
        responses=BorrowListOutSerializer,
    )
    def get(self, request):
        try:
            page = max(int(request.query_params.get("page", 1)), 1)
            page_size = min(max(int(request.query_params.get("page_size", 10)), 1), 50)
        except ValueError:
            return Response({"detail": "page 和 page_size 参数必须是正整数"}, status=status.HTTP_400_BAD_REQUEST)

        scope = request.query_params.get("scope", "outgoing")
        if scope == "outgoing":
            # 默认：我的书被借出的记录（一期行为不变）
            queryset = BorrowRecord.objects.filter(book__owner=request.user)
        elif scope == "incoming":
            # 三期：直接用 borrower 外键一层查询（替代二期 request__requester 跨两层 JOIN）。
            # 一期手工登记的记录 borrower=NULL，天然被排除；存量审批流记录已由 0009 迁移回填 borrower。
            queryset = BorrowRecord.objects.filter(borrower=request.user)
        else:
            return Response({"detail": "scope 参数只支持 outgoing / incoming"}, status=status.HTTP_400_BAD_REQUEST)

        # 借阅记录通过 book 外键跨表反查 owner（book__owner 跨表归属校验）
        # select_related 预加载 book：序列化 book 外键和 book_name 时不触发 N+1 查询
        queryset = queryset.select_related("book")
        status_filter = request.query_params.get("status")
        if status_filter:
            if status_filter == "borrowing":
                queryset = queryset.filter(return_date__isnull=True)
            elif status_filter == "returned":
                queryset = queryset.filter(return_date__isnull=False)
            else:
                return Response({"detail": "status 参数只支持 borrowing / returned"}, status=status.HTTP_400_BAD_REQUEST)

        # 排序白名单防注入；末尾追加 record_id 保证 OFFSET 分页稳定
        ordering = request.query_params.get("ordering")
        queryset = order_with_tiebreaker(
            queryset, ordering,
            allowed={
                "borrow_date": "borrow_date", "-borrow_date": "-borrow_date",
                "return_date": "return_date", "-return_date": "-return_date",
            },
            default_field="-created_at", pk_field="record_id",
        )
        if queryset is None:
            return Response({"detail": "ordering 参数不合法，仅支持 borrow_date/return_date（可加 - 前缀降序）"}, status=status.HTTP_400_BAD_REQUEST)

        # items 传原始 queryset 切片，由 BorrowListOutSerializer 统一序列化。
        # 不能先 .data 再放进去——那会把 list[dict] 二次序列化，外键字段拿到 int 触发 "'int' object has no attribute 'pk'"。
        result = {
            "total": queryset.count(),
            "page": page,
            "page_size": page_size,
            "items": queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(BorrowListOutSerializer(result).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="借出图书",
        description="登记借阅记录；书不存在/不属于你返回404，书已借出返回400。借阅状态由未归还记录派生，不再写 Book 字段",
        request=BorrowCreateSerializer,
        responses=BorrowOutSerializer,
    )
    def post(self, request):
        serializer = BorrowCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            with transaction.atomic():
                # 行锁书 + 事务内派生复查，替代旧的"读 borrow_status 字段 + 写字段"：
                # 消除 TOCTOU 竞态，状态唯一事实源是未归还的 BorrowRecord。
                # select_for_update 在 MySQL InnoDB 生效；SQLite 不支持会被 Django 忽略（单线程测试不受影响）。
                book = get_object_or_404(
                    Book.objects.select_for_update(),
                    book_id=data["book_id"], owner=request.user,
                )
                if BorrowRecord.objects.filter(book=book, return_date__isnull=True).exists():
                    return Response({"detail": "该书已借出，不能重复借出"}, status=status.HTTP_400_BAD_REQUEST)
                record = BorrowRecord.objects.create(
                    book=book,
                    borrower_name=data["borrower_name"],
                    due_date=data.get("due_date"),
                )
                # 不再写 book.borrow_status：状态由记录派生，借出即自动 borrowed
        except IntegrityError:
            # DB 部分唯一约束兜底并发穿透（SQLite 生效；MySQL 以行锁为主防线）
            return Response({"detail": "该书已借出，不能重复借出"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BorrowOutSerializer(record).data, status=status.HTTP_201_CREATED)

class BorrowReturnView(APIView):
    """归还图书"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="归还图书",
        description="登记归还日期；记录不存在/不属于你返回404，已归还过返回400。借阅状态由未归还记录派生，不再写 Book 字段",
        request=None,
        responses=BorrowOutSerializer,
    )
    def post(self, request, record_id: int):
        with transaction.atomic():
            # 行锁记录：事务内复查 return_date，防止并发重复归还；
            # book__owner 跨表条件保留 IDOR 防护（记录不存在 / 书不是我的 → 404）
            record = get_object_or_404(
                BorrowRecord.objects.select_for_update(),
                record_id=record_id, book__owner=request.user,
            )
            if record.return_date:
                return Response({"detail": "该书已归还，不能重复归还"}, status=status.HTTP_400_BAD_REQUEST)
            record.return_date = timezone.localdate()
            record.save(update_fields=["return_date"])
            # 不再写 book.borrow_status：记录一旦归还，派生状态自动恢复 available
        return Response(BorrowOutSerializer(record).data, status=status.HTTP_200_OK)