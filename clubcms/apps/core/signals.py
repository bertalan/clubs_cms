"""Signal handlers for the core app."""

from wagtail.log_actions import get_active_log_context


def approve_contribution(sender, instance, **kwargs):
    """
    Wagtail ``page_published`` handler: who publishes a contribution approves it.

    A signal, because the button of the editor, the workflows and a date to go online do not
    pass through the same view. To take the page offline later does not change the decision.
    """
    if instance.moderation_status == "approved":
        return
    instance.moderation_status = "approved"
    # Nobody if the page had a date to go online.
    instance.moderated_by = get_active_log_context().user or instance.moderated_by
    instance.save(update_fields=["moderation_status", "moderated_by"])
