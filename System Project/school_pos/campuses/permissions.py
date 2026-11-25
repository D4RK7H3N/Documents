"""Campus access scoping.

Deny by default: a user with no campuses and no all-campuses flag sees nothing.
A missing StaffProfile is treated as "no campuses" rather than an error.
"""
from django.core.exceptions import FieldDoesNotExist

from staff.models import StaffProfile

from .models import Campus


def all_campus_ids():
    return set(Campus.objects.values_list("id", flat=True))


def allowed_campus_ids(user):
    """Campus ids this user may read. Empty set means no access at all."""
    if not user or not getattr(user, "is_authenticated", False):
        return set()
    if getattr(user, "is_superuser", False):
        return all_campus_ids()
    # Query directly: the reverse one-to-one can be cached and stale on a
    # user instance that was loaded before an admin changed the profile.
    profile = StaffProfile.objects.filter(user=user).first()
    if profile is None:
        return set()
    if profile.all_campuses:
        return all_campus_ids()
    return set(profile.campuses.values_list("id", flat=True))


def scope_queryset(queryset, user):
    """Filter a queryset to the user's campuses (no-op for campus-free models)."""
    try:
        queryset.model._meta.get_field("campus")
    except FieldDoesNotExist:
        return queryset
    return queryset.filter(campus_id__in=allowed_campus_ids(user))


class CampusScopedMixin:
    """Add to any viewset whose model has a ``campus`` field."""

    def get_queryset(self):
        return scope_queryset(super().get_queryset(), self.request.user)
