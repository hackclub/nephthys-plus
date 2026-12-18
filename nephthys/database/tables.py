from piccolo.columns import Boolean
from piccolo.columns import Bytea
from piccolo.columns import ForeignKey
from piccolo.columns import Integer
from piccolo.columns import LazyTableReference
from piccolo.columns import M2M
from piccolo.columns import OnDelete
from piccolo.columns import OnUpdate
from piccolo.columns import Serial
from piccolo.columns import Text
from piccolo.columns import Timestamptz
from piccolo.columns import Varchar
from piccolo.columns.defaults.timestamptz import TimestamptzNow
from piccolo.table import Table

from nephthys.database.enums import FeedbackRatingColumn
from nephthys.database.enums import TicketStatus
from nephthys.database.enums import TicketStatusColumn
from nephthys.database.enums import UserType
from nephthys.database.enums import UserTypeColumn


def table_ref(table: str) -> LazyTableReference:
    """Shorthand for the LazyTableReference constructor."""
    return LazyTableReference(table, module_path=__name__)


class User(Table, tablename="User"):
    id = Serial(primary_key=True, unique=True)
    slack_id = Text(db_column_name="slackId", unique=True)
    username = Text(null=True)
    admin = Boolean(default=False)
    helper = Boolean(default=False)
    app_home_last_view = Text(null=True, db_column_name="appHomeLastView")

    team_tag_subscriptions = M2M(table_ref("UserTagSubscription"))

    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")
    skip_resolve_confirm = Boolean(
        default=False, db_column_name="skipResolveConfirm"
    )  # for resolve confirmation skip
    hide_jev_notes = Boolean(default=False, db_column_name="hideJevNotes")


class Ticket(Table, tablename="Ticket"):
    id = Serial(primary_key=True, unique=True)
    title = Text(null=True)
    description = Text()
    status = TicketStatusColumn(default=TicketStatus.OPEN)

    msg_ts = Text(db_column_name="msgTs", unique=True)
    ticket_ts = Text(db_column_name="ticketTs", unique=True)

    last_msg_at = Timestamptz(default=TimestamptzNow(), db_column_name="lastMsgAt")
    last_msg_by = UserTypeColumn(default=UserType.AUTHOR, db_column_name="lastMsgBy")

    opened_by = ForeignKey(
        references=User,
        db_column_name="openedById",
        on_delete=OnDelete.restrict,
        on_update=OnUpdate.cascade,
    )
    reopened_by = ForeignKey(
        references=User,
        db_column_name="reopenedById",
        null=True,
        on_delete=OnDelete.set_null,
        on_update=OnUpdate.cascade,
    )
    closed_by = ForeignKey(
        references=User,
        db_column_name="closedById",
        null=True,
        on_delete=OnDelete.set_null,
        on_update=OnUpdate.cascade,
    )
    assigned_to = ForeignKey(
        references=User,
        db_column_name="assignedToId",
        null=True,
        on_delete=OnDelete.set_null,
        on_update=OnUpdate.cascade,
    )

    assigned_at = Timestamptz(null=True, db_column_name="assignedAt")
    first_reply_at = Timestamptz(null=True, default=None, db_column_name="firstReplyAt")
    ai_reply_at = Timestamptz(null=True, default=None, db_column_name="aiReplyAt")
    closed_at = Timestamptz(null=True, db_column_name="closedAt")
    reopened_at = Timestamptz(null=True, db_column_name="reopenedAt")

    team_tags = M2M(table_ref("TagsOnTickets"))
    question_tag = ForeignKey(
        references="QuestionTag",
        db_column_name="questionTagId",
        null=True,
        on_delete=OnDelete.set_null,
        on_update=OnUpdate.cascade,
    )
    category_tag = ForeignKey(
        references="CategoryTag",
        db_column_name="categoryTagId",
        null=True,
        on_delete=OnDelete.set_null,
        on_update=OnUpdate.cascade,
    )
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class QuestionTag(Table, tablename="QuestionTag"):
    id = Serial(primary_key=True, unique=True)
    label = Text(unique=True)
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class TeamTag(Table, tablename="Tag"):
    id = Serial(primary_key=True, unique=True)
    name = Text(unique=True)
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")

    tag_subscriptions = M2M(table_ref("UserTagSubscription"))
    tickets = M2M(table_ref("TagsOnTickets"))


class CategoryTag(Table, tablename="CategoryTag"):
    id = Serial(primary_key=True, unique=True)
    name = Text(unique=True)
    slug = Text(unique=True)
    description = Text(null=True)
    created_by = ForeignKey(references=User, db_column_name="createdById", null=True)
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class BotMessage(Table, tablename="BotMessage"):
    id = Serial(primary_key=True, unique=True)
    ts = Text()
    channel_id = Text(db_column_name="channelId")
    ticket = ForeignKey(
        references=Ticket, db_column_name="ticketId", on_delete=OnDelete.cascade
    )
    # Unimplemented: ts + channel_id should be unique together


class TagsOnTickets(Table, tablename="tags_on_tickets"):
    ticket = ForeignKey(
        references=Ticket,
        db_column_name="ticketId",
        primary_key=True,
        on_delete=OnDelete.cascade,
    )
    tag = ForeignKey(
        references=TeamTag,
        db_column_name="tagId",
        primary_key=True,
        on_delete=OnDelete.cascade,
    )
    assigned_at = Timestamptz(default=TimestamptzNow(), db_column_name="assignedAt")


class UserTagSubscription(Table, tablename="user_tag_subscriptions"):
    user = ForeignKey(
        references=User,
        db_column_name="userId",
        primary_key=True,
        on_delete=OnDelete.cascade,
    )
    tag = ForeignKey(
        references=TeamTag,
        db_column_name="tagId",
        primary_key=True,
        on_delete=OnDelete.cascade,
    )
    subscribed_at = Timestamptz(default=TimestamptzNow(), db_column_name="subscribedAt")


class Feedback(Table, tablename="Feedback"):
    id = Serial(primary_key=True, unique=True)
    ticket = ForeignKey(
        references=Ticket,
        db_column_name="ticketId",
    )
    created_by = ForeignKey(
        references=User,
        db_column_name="createdById",
    )
    rating = FeedbackRatingColumn()
    score = Integer(null=True)
    text = Varchar(null=True, length=32000)
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class TicketNote(Table, tablename="ticket_note"):
    """An internal helper note on a ticket, shown in dashboards and never in Slack."""

    id = Serial(primary_key=True, unique=True)
    ticket = ForeignKey(
        references=Ticket,
        db_column_name="ticketId",
        on_delete=OnDelete.cascade,
    )
    author = ForeignKey(
        references=User,
        db_column_name="authorId",
    )
    text = Text()
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class AiResponse(Table, tablename="ai_response"):
    """AI answers and helper feedback, retained even after a ticket is deleted."""

    id = Serial(primary_key=True, unique=True)
    channel_id = Text()
    message_ts = Text()
    thread_ts = Text()
    program = Text()
    question = Text()
    response = Text()
    model = Text()
    rejected_by = Text(null=True, default=None)
    reason = Text(null=True, default=None)
    rejected_at = Timestamptz(null=True, default=None)
    removed_at = Timestamptz(null=True, default=None)
    created_at = Timestamptz(default=TimestamptzNow())


class Macro(Table, tablename="Macro"):
    id = Serial(primary_key=True, unique=True)
    name = Text()
    message = Text()
    resolve_ticket = Boolean(default=True, db_column_name="resolveTicket")
    can_run_on_closed = Boolean(default=False, db_column_name="canRunOnClosed")
    post_as_helper = Boolean(default=False, db_column_name="postAsHelper")
    program = Text(null=True)
    created_at = Timestamptz(default=TimestamptzNow(), db_column_name="createdAt")


class NpsAnchor(Table, tablename="nps_anchor"):
    id = Serial(primary_key=True, unique=True)
    channel_id = Text(unique=True)
    message_ts = Text()


class Anchor(Table, tablename="anchor"):
    """The live anchor message kept at the bottom of a channel."""

    id = Serial(primary_key=True, unique=True)
    channel_id = Text(unique=True)
    text = Text()
    enabled = Boolean(default=False)
    message_ts = Text(null=True)
    posted_at = Timestamptz(null=True)
    created_at = Timestamptz(default=TimestamptzNow())


class AnchorProposal(Table, tablename="anchor_proposal"):
    """A pending change to a channel's anchor, awaiting helper approvals.

    At most one proposal exists per channel at a time; a new one replaces it.
    """

    id = Serial(primary_key=True, unique=True)
    channel_id = Text(unique=True)
    text = Text()
    enabled = Boolean(default=True)
    proposer = Text()
    created_at = Timestamptz(default=TimestamptzNow())


class AnchorApproval(Table, tablename="anchor_approval"):
    # The migration adds a composite UNIQUE (proposal_id, approver) so a helper can't
    # approve the same proposal twice; Piccolo can't express a composite unique
    # constraint on the table class, so it lives only in the migration SQL.
    id = Serial(primary_key=True, unique=True)
    proposal = ForeignKey(
        references=AnchorProposal,
        db_column_name="proposal_id",
        on_delete=OnDelete.cascade,
    )
    approver = Text()
    created_at = Timestamptz(default=TimestamptzNow())


class AppSetting(Table, tablename="app_setting"):
    """Settings helpers change from the App Home, overriding the env defaults."""

    id = Serial(primary_key=True, unique=True)
    key = Text(unique=True)
    value = Text()


class HelperToken(Table, tablename="helper_token"):
    id = Serial(primary_key=True, unique=True)
    user = ForeignKey(
        references=User,
        db_column_name="user_id",
        unique=True,
    )
    access_token = Text()
    created_at = Timestamptz(default=TimestamptzNow())


class APIKey(Table, tablename="api_key"):
    id = Serial(primary_key=True, unique=True)
    user = ForeignKey(
        references=User,
        db_column_name="user_id",
    )
    label = Text()
    api_key_hash = Bytea(unique=True)
    api_key_censored = Text()
    created_at = Timestamptz(default=TimestamptzNow())


class KbProposalMessage(Table, tablename="kb_proposal_message"):
    """The BTS channel message for a knowledge base proposal, so it can be
    updated when the proposal is approved, rejected or withdrawn."""

    id = Serial(primary_key=True, unique=True)
    space = Text()
    proposal_id = Integer()
    channel_id = Text()
    ts = Text()
