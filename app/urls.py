from django.urls import path
from app.views import (
    RegisterView, LoginView, MeView,
    BookListView, BookDetailView,
    LibraryListView, LibraryDetailView, LibraryBookActionView,
    BorrowListCreateView, BorrowReturnView,
    BorrowRequestCreateView, BorrowRequestSentListView, BorrowRequestReceivedListView,
    BorrowRequestApproveView, BorrowRequestRejectView,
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
    # API 文档
    path("schema", SpectacularAPIView.as_view(), name="schema"),
    path("docs", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui")
]