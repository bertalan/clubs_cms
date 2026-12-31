"""
Custom Wagtail admin panels for members app.
"""

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import FieldPanel, Panel

from apps.members import two_step


class DisplayPanel(FieldPanel):
    """A field to read only, in the words of the ``get_<field>_display()`` of its model."""

    def __init__(self, field_name, **kwargs):
        super().__init__(field_name, **{**kwargs, "read_only": True})

    class BoundPanel(FieldPanel.BoundPanel):
        @cached_property
        def value_from_instance(self):
            return getattr(self.instance, f"get_{self.field_name}_display")()


class CardActionsPanel(Panel):
    """
    Custom panel that displays card action buttons (Issue/Renew/Suspend/Terminate).
    """

    class BoundPanel(Panel.BoundPanel):
        template_name = "admin/members/panels/card_actions.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            instance = self.instance

            if instance and instance.pk:
                context["instance"] = instance
                context["has_card"] = bool(instance.card_number)
                context["is_active"] = instance.is_active_member
                context["card_number"] = instance.card_number
                context["membership_date"] = instance.membership_date
                context["membership_expiry"] = instance.membership_expiry
                context["days_to_expiry"] = instance.days_to_expiry
                context["card_status"] = instance.card_status
                context["card_status_display"] = instance.get_card_status_display()
                context["card_status_reason"] = instance.card_status_reason
                context["card_status_changed"] = instance.card_status_changed
                context["pending_request"] = instance.request_before_renewal
                context["can_decide"] = self.request.user.has_perm(
                    "members.change_membershiprequest"
                )
                
                # Get user's products with locale info
                from wagtail.models import Locale
                from django.utils.translation import get_language
                
                # Get products, preferring current locale
                current_lang = get_language() or 'it'
                try:
                    current_locale = Locale.objects.get(language_code=current_lang)
                except Locale.DoesNotExist:
                    current_locale = Locale.get_default()
                
                # Get all products for this user
                user_products = instance.products.all()
                
                # Group by translation_key to show one per product
                seen_keys = set()
                products_list = []
                for product in user_products:
                    if product.translation_key not in seen_keys:
                        seen_keys.add(product.translation_key)
                        # Try to get localized version
                        localized = user_products.filter(
                            translation_key=product.translation_key,
                            locale=current_locale
                        ).first()
                        if localized:
                            products_list.append(localized)
                        else:
                            products_list.append(product)
                
                context["user_products"] = products_list
            else:
                context["instance"] = None
                context["has_card"] = False
                context["user_products"] = []

            return context


class RequestActionsPanel(Panel):
    """
    Custom panel that displays request details, user info, product info,
    and approve/reject buttons for MembershipRequest.
    """

    class BoundPanel(Panel.BoundPanel):
        template_name = "admin/members/panels/request_actions.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            instance = self.instance

            if instance and instance.pk:
                context["instance"] = instance
                context["is_pending"] = instance.status == "pending"
                context["status"] = instance.status
                context["status_display"] = instance.get_status_display()
                
                # User information
                user = instance.user
                if user:
                    context["user"] = user
                    context["user_edit_url"] = reverse("clubusers:edit", args=[user.pk])
                    context["user_full_name"] = user.get_full_name() or user.username
                    context["user_email"] = user.email
                    context["user_has_card"] = bool(user.card_number)
                    context["user_card_number"] = user.card_number
                    context["user_membership_expiry"] = user.membership_expiry
                    context["user_is_active_member"] = user.is_active_member
                else:
                    context["user_full_name"] = _("Former member")
                
                # Product information (with locale handling)
                product = instance.product
                context["product"] = product
                context["product_name"] = product.name
                context["product_price"] = product.price
                context["product_validity"] = product.validity_label
                context["product_available_from"] = product.available_from
                context["product_available_until"] = product.available_until
                context["product_is_purchasable"] = product.is_purchasable
                
                # Check if user already has this product, and is not renewing it
                user_has_product = bool(user) and not user.is_renewal_open and (
                    user.held_products.filter(translation_key=product.translation_key).exists()
                )
                context["user_has_product"] = user_has_product
                
            else:
                context["instance"] = None
                context["is_pending"] = False

            return context


class TwoStepPanel(Panel):
    """Whether the login has a second step, and the way to reset it. For superusers."""

    class BoundPanel(Panel.BoundPanel):
        template_name = "admin/members/panels/two_step.html"

        def is_shown(self):
            return (
                super().is_shown()
                and bool(self.instance.pk)
                and self.request.user.is_superuser
            )

        def get_context_data(self, parent_context=None):
            return {
                **super().get_context_data(parent_context),
                "instance": self.instance,
                "is_on": two_step.is_on(self.instance),
                "is_own": self.instance == self.request.user,
            }
