# D:\project\Python\MyLibrary\app\urls.py
from django.urls import path
from app.views import (
    RegisterView, LoginView, MeView,
    BookListView, BookDetailView,
    LibraryListView, LibraryDetailView, LibraryBookActionView,
    BorrowListCreateView, BorrowReturnView,
    BorrowRequestCreateView, BorrowRequestSentListView, BorrowRequestReceivedListView,
    BorrowRequestApproveView, BorrowRequestRejectView, BorrowRequestCancelView,
    FriendRequestCreateView, FriendRequestSentListView, FriendRequestReceivedListView,
    FriendRequestAcceptView, FriendRequestRejectView, FriendRequestCancelView,
    FriendListView, FriendDeleteView,
    StatsOverviewView,
    NotificationListView, NotificationReadView, NotificationReadAllView,
    HealthView,
)
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("user/register", RegisterView.as_view(), name="user-register"),
    path("user/login", LoginView.as_view(), name="user-login"),
    path("user/me", MeView.as_view(), name="user-me"),
    # 图书管理
    path("book", BookListView.as_view(), name="book-list"),
    path("book/<int:book_id>", BookDetailView.as_view(), name="book-detail"),
    # 个人图书馆
    path("library", LibraryListView.as_view(), name="library-list"),
    path("library/<int:library_id>", LibraryDetailView.as_view(), name="library-detail"),
    path("library/<int:library_id>/books", LibraryBookActionView.as_view(), name="library-move-books"),
    path("library/<int:library_id>/books/<int:book_id>", LibraryBookActionView.as_view(), name="library-remove-book"),
    # 借阅流程
    path("borrow", BorrowListCreateView.as_view(), name="borrow-list"),
    path("borrow/<int:record_id>/return", BorrowReturnView.as_view(), name="borrow-return"),
    # 借阅申请审批流（二期）
    path("borrow-request", BorrowRequestCreateView.as_view(), name="borrow-request-create"),
    path("borrow-request/sent", BorrowRequestSentListView.as_view(), name="borrow-request-sent"),
    path("borrow-request/received", BorrowRequestReceivedListView.as_view(), name="borrow-request-received"),
    path("borrow-request/<int:request_id>/approve", BorrowRequestApproveView.as_view(), name="borrow-request-approve"),
    path("borrow-request/<int:request_id>/reject", BorrowRequestRejectView.as_view(), name="borrow-request-reject"),
    path("borrow-request/<int:request_id>/cancel", BorrowRequestCancelView.as_view(), name="borrow-request-cancel"),
    # 好友体系（三期）
    path("friend-request", FriendRequestCreateView.as_view(), name="friend-request-create"),
    path("friend-request/sent", FriendRequestSentListView.as_view(), name="friend-request-sent"),
    path("friend-request/received", FriendRequestReceivedListView.as_view(), name="friend-request-received"),
    path("friend-request/<int:request_id>/accept", FriendRequestAcceptView.as_view(), name="friend-request-accept"),
    path("friend-request/<int:request_id>/reject", FriendRequestRejectView.as_view(), name="friend-request-reject"),
    path("friend-request/<int:request_id>/cancel", FriendRequestCancelView.as_view(), name="friend-request-cancel"),
    path("friend", FriendListView.as_view(), name="friend-list"),
    path("friend/<int:user_id>", FriendDeleteView.as_view(), name="friend-delete"),
    # 概览统计（三期可选 v0.3.1）
    path("stats/overview", StatsOverviewView.as_view(), name="stats-overview"),
    # 站内通知（四期可选 v0.4.1）
    path("notification", NotificationListView.as_view(), name="notification-list"),
    path("notification/read-all", NotificationReadAllView.as_view(), name="notification-read-all"),
    path("notification/<int:notification_id>/read", NotificationReadView.as_view(), name="notification-read"),
    # 健康检查（免认证，部署平台探活 / 监控用）
    path("health", HealthView.as_view(), name="health"),
    # API 文档
    path("schema", SpectacularAPIView.as_view(), name="schema"),
    path("docs", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui")
]