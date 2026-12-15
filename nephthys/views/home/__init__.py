from enum import Enum


class AppHomeView(Enum):
    id: str
    label: str

    DASHBOARD = "dashboard", "Dashboard"
    OPEN_TICKETS = "open-tickets", "Open Tickets"
    TAGS = "tags", "Tags"
    MY_STATS = "my-stats", "My Stats"
    MACROS = "macros", "Macros"
    AI_FEEDBACK = "ai-feedback", "AI Feedback"
    DECISIONS = "decisions", "Decisions"
    KNOWLEDGE = "knowledge", "Knowledge"
    PREFERENCES = "preferences", "Preferences"

    def __new__(cls, id: str, label: str):
        member = object.__new__(cls)
        member._value_ = id
        member.id = id
        member.label = label
        return member
