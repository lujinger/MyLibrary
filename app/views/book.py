from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models.book import Book
from app.models.library import Library
from app.permissions import IsOwner
from app.serializers.book import (
    BookCreateSerializer,
    BookUpdateSerializer,
    BookOutSerializer,
    BookListOutSerializer,
)
from app.utils import friend_ids, get_visible_book, order_with_tiebreaker, with_active_borrow

class BookListView(APIView):
    """图书列表（我的 / 公开 / 好友） + 新增图书"""

    permission_classes = [IsAuthenticated]
    serializer_class = BookCreateSerializer

    @extend_schema(
        summary="查询图书列表",
        description="默认返回当前用户的图书；scope=public 返回他人的公开图书；scope=friends 返回好友的可借书（public + friends_only）。支持按书名/作者模糊搜索、排序、可见性过滤与分页。",
        parameters=[
            OpenApiParameter(name='keyword', description='搜索关键词（匹配书名或作者）', required=False, type=str),
            OpenApiParameter(name='library_id', description='按图书馆过滤（仅默认 scope 生效）', required=False, type=int),
            OpenApiParameter(name='scope', description='不传=我的图书；public=他人的公开图书；friends=好友的可借书', required=False, type=str),
            OpenApiParameter(name='permission', description='按可见性过滤（仅默认 scope 生效）：public/private/friends_only', required=False, type=str),
            OpenApiParameter(name='ordering', description='排序：created_at/updated_at/book_name/view_count，前缀 - 降序', required=False, type=str),
            OpenApiParameter(name='page', description='页码，默认1', required=False, type=int),
            OpenApiParameter(name='page_size', description='每页数量，默认10，最大50', required=False, type=int),
        ],
        responses=BookListOutSerializer,
    )
    def get(self, request):
        keyword = request.query_params.get('keyword', '').strip()
        try:
            page = max(int(request.query_params.get('page', 1)), 1)
            page_size = min(max(int(request.query_params.get('page_size', 10)), 1), 50)
        except ValueError:
            return Response({'detail': 'page 和 page_size 参数必须是正整数'}, status=status.HTTP_400_BAD_REQUEST)

        scope = request.query_params.get('scope')
        is_default_scope = scope is None or scope == ''
        if is_default_scope:
            # 默认：只返回当前登录用户的图书（一期行为不变）
            queryset = Book.objects.filter(owner=request.user)
        elif scope == 'public':
            # 他人的公开图书：自己的书走默认列表，避免重复（含好友的 public 书）
            queryset = Book.objects.filter(Q(permission='public') & ~Q(owner=request.user))
        elif scope == 'friends':
            # 好友的所有可借书：public + friends_only，不含 private
            queryset = Book.objects.filter(
                Q(owner__in=friend_ids(request.user)) & Q(permission__in=['public', 'friends_only'])
            )
        else:
            return Response({'detail': 'scope 参数只支持 public / friends'}, status=status.HTTP_400_BAD_REQUEST)

        # permission 过滤仅对默认 scope（我的书）生效，可与 keyword/library_id 叠加；
        # scope=public/friends 时他人书本就受限，传 permission 宽松忽略不报错
        permission = request.query_params.get('permission')
        if permission:
            if permission not in ('public', 'private', 'friends_only'):
                return Response({'detail': 'permission 参数只支持 public / private / friends_only'}, status=status.HTTP_400_BAD_REQUEST)
            if is_default_scope:
                queryset = queryset.filter(permission=permission)

        # library_id 仅在默认 scope 下有意义：浏览他人书时不知道他人的馆 ID
        library_id = request.query_params.get('library_id')
        if library_id and is_default_scope:
            try:
                queryset = queryset.filter(library_id=int(library_id))
            except ValueError:
                return Response({'detail': 'library_id 必须是整数'}, status=status.HTTP_400_BAD_REQUEST)
        if keyword:
            queryset = queryset.filter(Q(book_name__icontains=keyword) | Q(author__icontains=keyword))

        # 注解 active_borrow_exists：出参 borrow_status 由未归还借阅记录派生，列表零 N+1
        queryset = with_active_borrow(queryset)

        # 排序白名单防注入；末尾追加 book_id 保证 OFFSET 分页稳定（微秒时间戳撞车不丢/不重）
        ordering = request.query_params.get('ordering')
        queryset = order_with_tiebreaker(
            queryset, ordering,
            allowed={
                'created_at': 'created_at', '-created_at': '-created_at',
                'updated_at': 'updated_at', '-updated_at': '-updated_at',
                'book_name': 'book_name', '-book_name': '-book_name',
                'view_count': 'view_count', '-view_count': '-view_count',
            },
            default_field='-created_at', pk_field='book_id',
        )
        if queryset is None:
            return Response({'detail': 'ordering 参数不合法，仅支持 created_at/updated_at/book_name/view_count（可加 - 前缀降序）'}, status=status.HTTP_400_BAD_REQUEST)

        # items 传原始 queryset 切片，由 BookListOutSerializer 统一序列化，消除双重序列化反模式
        result = {
            'total': queryset.count(),
            'page': page,
            'page_size': page_size,
            'items': queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(BookListOutSerializer(result).data, status=status.HTTP_200_OK)

    @extend_schema(
        summary="新增图书",
        description="不传 library_id 时自动放入默认图书馆",
        request=BookCreateSerializer, responses=BookOutSerializer,
    )
    def post(self, request):
        serializer = BookCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            library = self._resolve_library(request)
        except ValueError:
            return Response({'detail': 'library_id 必须是整数'}, status=status.HTTP_400_BAD_REQUEST)
        # 关键：创建书时必须把 library 一并传入，否则 library_id 为空触发 NOT NULL 约束
        book = serializer.save(owner=request.user, library=library)
        return Response(BookOutSerializer(book).data, status=status.HTTP_201_CREATED)

    def _resolve_library(self, request) -> Library:
        # library_id 不在 BookCreateSerializer 白名单内，这里直接从原始请求数据读取
        library_id = request.data.get('library_id')
        if library_id:
            # 带上 owner 条件：传别人的馆 → 404（IDOR 防护）
            return get_object_or_404(Library, library_id=int(library_id), owner=request.user)
        # 注册信号保证每个用户必有默认馆
        return get_object_or_404(Library, owner=request.user, is_default=True)

class BookDetailView(APIView):
    """图书详情（含他人公开/好友可见书只读浏览）/ 更新 / 删除"""

    serializer_class = BookUpdateSerializer

    def get_permissions(self):
        # GET 允许浏览他人的 public / 好友的 friends_only 书（仅 IsAuthenticated）；写操作仍要求属主（IsOwner）
        if self.request.method == 'GET':
            return [IsAuthenticated()]
        return [IsAuthenticated(), IsOwner()]

    def get_object(self, book_id: int) -> Book:
        # 写操作：书不存在 / 属于他人 → 均 404（IDOR 信息泄露防护）
        return get_object_or_404(Book, book_id=book_id, owner=self.request.user)

    def _get_visible_book(self, book_id: int) -> Book:
        # 读操作：三档可见性（自己 / public / 好友的 friends_only），不可见统一 404
        return get_visible_book(self.request.user, book_id)

    @extend_schema(summary="查询图书详情", responses=BookOutSerializer)
    def get(self, request, book_id: int):
        book = self._get_visible_book(book_id)
        return Response(BookOutSerializer(book).data, status=status.HTTP_200_OK)

    @extend_schema(summary="全量更新图书", request=BookUpdateSerializer, responses=BookOutSerializer)
    def put(self, request, book_id: int):
        return self._update(request, book_id, partial=False)

    @extend_schema(summary="部分更新图书", request=BookUpdateSerializer, responses=BookOutSerializer)
    def patch(self, request, book_id: int):
        return self._update(request, book_id, partial=True)

    @extend_schema(summary="删除图书", responses=None)
    def delete(self, request, book_id: int):
        book = self.get_object(book_id)
        book.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _update(self, request, book_id: int, partial: bool):
        book = self.get_object(book_id)
        serializer = BookUpdateSerializer(book, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(BookOutSerializer(book).data, status=status.HTTP_200_OK)