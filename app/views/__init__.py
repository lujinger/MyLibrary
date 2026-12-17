from app.views.auth import RegisterView, LoginView, MeView
from app.views.book import BookListView, BookDetailView
from app.views.library import LibraryListView, LibraryDetailView, LibraryBookActionView
from app.views.borrow import BorrowListCreateView, BorrowReturnView
from app.views.borrow_request import (
    BorrowRequestCreateView, BorrowRequestSentListView, BorrowRequestReceivedListView,
    BorrowRequestApproveView, BorrowRequestRejectView, BorrowRequestCancelView,
)
from app.views.friend import (
    FriendRequestCreateView, FriendRequestSentListView, FriendRequestReceivedListView,
    FriendRequestAcceptView, FriendRequestRejectView, FriendRequestCancelView,
    FriendListView, FriendDeleteView,
)
from app.views.notification import (
    NotificationListView, NotificationReadView, NotificationReadAllView,
)
from app.views.stats import StatsOverviewView
from app.views.health import HealthView

__all__ = ["RegisterView", "LoginView", "MeView", "BookListView", "BookDetailView",
           "LibraryListView", "LibraryDetailView", "LibraryBookActionView",
           "BorrowListCreateView", "BorrowReturnView",
           "BorrowRequestCreateView", "BorrowRequestSentListView", "BorrowRequestReceivedListView",
           "BorrowRequestApproveView", "BorrowRequestRejectView", "BorrowRequestCancelView",
           "FriendRequestCreateView", "FriendRequestSentListView", "FriendRequestReceivedListView",
           "FriendRequestAcceptView", "FriendRequestRejectView", "FriendRequestCancelView",
           "FriendListView", "FriendDeleteView", "StatsOverviewView",
           "NotificationListView", "NotificationReadView", "NotificationReadAllView",
           "HealthView"]