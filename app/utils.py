from django.db.models import Q
from django.shortcuts import get_object_or_404

from app.models import Book, Friendship

def friend_ids(user) -> set:
    """返回当前用户的好友 user_id 集合（用于行级可见性过滤）

    Friendship 是无向关系（user_a < user_b 去重），取对端：
    我是 a 取 b，我是 b 取 a。"""
    qs = Friendship.objects.filter(Q(user_a=user) | Q(user_b=user))
    ids = set()
    for a_id, b_id in qs.values_list("user_a_id", "user_b_id"):
        ids.add(b_id if a_id == user.pk else a_id)
    return ids

def visible_books_q(user) -> Q:
    """图书三档可见性条件：
    - 自己的书
    - 他人的 public 书
    - 好友的 friends_only 书（private 一律不可见）

    非好友的 friends_only 不满足第三个分支，自然被排除（404，不泄露存在性）。"""
    return (
        Q(owner=user)
        | Q(permission="public")
        | (Q(permission="friends_only") & Q(owner__in=friend_ids(user)))
    )

def get_visible_book(user, book_id: int) -> Book:
    """按三档可见性取书；不可见/不存在统一 404（IDOR 信息泄露防护）。
    book.py 详情读、borrow_request.py 发起申请共用此函数。"""
    return get_object_or_404(Book, visible_books_q(user), book_id=book_id)

def parse_page(request):
    """统一分页解析；非法返回 (None, None)。"""
    try:
        page = max(int(request.query_params.get("page", 1)), 1)
        page_size = min(max(int(request.query_params.get("page_size", 10)), 1), 50)
    except ValueError:
        return None, None
    return page, page_size