"""客服会话路由（I09-T01）。"""
from django.urls import path

from .views import (
    ConversationDetailView,
    ConversationListCreateView,
    ConversationMessagesView,
    SupportConversationClaimView,
    SupportConversationListView,
)

urlpatterns = [
    path(
        "conversations/",
        ConversationListCreateView.as_view(),
        name="conversation-list",
    ),
    path(
        "conversations/<int:pk>/",
        ConversationDetailView.as_view(),
        name="conversation-detail",
    ),
    path(
        "conversations/<int:pk>/messages/",
        ConversationMessagesView.as_view(),
        name="conversation-messages",
    ),
    path(
        "support/conversations/",
        SupportConversationListView.as_view(),
        name="support-conversation-list",
    ),
    path(
        "support/conversations/<int:pk>/claim/",
        SupportConversationClaimView.as_view(),
        name="support-conversation-claim",
    ),
]
