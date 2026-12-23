from nephthys.transcripts.transcript import Transcript


class Tailon(Transcript):
    """Transcript for Tailon YSWS"""

    program_name: str = "Tailon"
    program_owner: str = "U09HQH0PNEN"

    help_channel: str = "C0C95C9D52B"  # #tailon-help
    team_channel: str = "C0CQT3Q07UP"

    faq_link: str = "https://hackclub.enterprise.slack.com/docs/T0266FRGM/F0CRCQ651TN"

    first_ticket_create: str = f"Hey (user)! Looks like it's your first time in here, welcome to Tailon :rex: Someone will be along to help you soon. While you wait, give the <{faq_link}|FAQ> a quick look, your answer might already be in there! And drop any details that might help (your project name, screenshots, error messages) right here in this thread! :blahaj-heart:"
    ticket_create: str = f"Got it! :rex: Someone will be along to help you soon. In the meantime, the <{faq_link}|FAQ> might already have your answer! Add any extra details right here in this thread, and if you figure it out yourself, hit the button below so we know you're sorted! :blahaj-heart:"
    resolve_ticket_button: str = "I'm good now!"
    ticket_resolve: str = "Yay! :yayayayayay: <@{user_id}> marked this as solved. Got another question? Post another message and we'll help you out. Now go ship something awesome!"
    ticket_resolve_stale: str = f"This one's been quiet for a while, so I'm tucking it away :cat-sleep: If you still need help, just start a new post in <#{help_channel}>!"
    ticket_reopen: str = "<@{helper_slack_id}> reopened this post! Someone will be with you again shortly :rex:"
    thread_broadcast_delete: str = "Psst, please keep replies in the thread so it's easier to follow :threadparrot:"

    faq_macro: str = f"Hey (user)! This one's already answered in the <{faq_link}|FAQ>, go give it a sniff :rex:\n\n_I've marked this question as resolved, so please start a new post if you need more help!_"
    not_allowed_channel: str = f"Heya, it looks like you're not supposed to be in that channel. If that's wrong, please talk to <@{program_owner}>!"
