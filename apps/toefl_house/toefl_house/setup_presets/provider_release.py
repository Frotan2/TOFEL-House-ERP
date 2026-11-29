"""Narrow the provider release gate to the native first-owner setup hook."""
import json
from pathlib import Path
import re
import sys

_INSTALLED_IDENTITY_PATTERNS = {
    "source_revision": r"[0-9a-f]{40}",
    "image_id": r"sha256:[0-9a-f]{64}",
    "internal_setup_sha256": r"[0-9a-f]{64}",
    "internal_installation_id": r"[0-9a-f]{32}",
}

def has_verified_factory_release() -> bool:
    activation = Path("/run/activation")
    if not (activation / "customer-release.json").is_file():
        return False
    import frappe

    if frappe.local.site != "toeflhouse.localhost":
        return False
    # These modules are shipped by the read-only application image, not the
    # customer site. Sites without that image retain the normal wizard roles.
    if "/product" not in sys.path:
        sys.path.insert(0, "/product")
    from customer_release import verify
    from update_engine import UpdateError

    try:
        verify(activation)
    except UpdateError:
        return False
    return True


def has_verified_internal_installation() -> bool:
    """True on a site installed by the institute's own Windows Setup EXE.

    Owner decision (2026-11-28): the internal Setup EXE is a supported
    single-Owner deployment. Its installer records the verified image, the
    exact Setup digest and a unique installation id before the site exists;
    the record is mounted read-only into the application containers.
    """
    path = Path("/run/activation") / "installed-image-identity.json"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 16384:
            return False
        import frappe

        if frappe.local.site != "toeflhouse.localhost":
            return False
        identity = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return False
    if (not isinstance(identity, dict) or identity.get("schema_version") != 1
            or identity.get("document_type") != "toefl-house-erp-installed-image"
            or identity.get("provenance") != "factory"):
        return False
    return all(isinstance(identity.get(key), str) and re.fullmatch(pattern, identity[key])
               for key, pattern in _INSTALLED_IDENTITY_PATTERNS.items())


def guided_first_use() -> bool:
    """Guided Owner setup: a signed factory release or the internal Setup EXE."""
    return has_verified_factory_release() or has_verified_internal_installation()


def first_owner_enrollment_allowed(candidate_user: str) -> bool:
    import frappe

    if (not isinstance(candidate_user, str) or not candidate_user
            or candidate_user in ("Administrator", "Guest")):
        return False

    if not frappe.flags.in_setup_wizard or frappe.session.user != "Administrator":
        return False
    from toefl_house.security import REFUSED, site_mode

    if site_mode() != REFUSED or not guided_first_use():
        return False
    # Serialize the check against another first-owner enrollment. The second
    # query uses a locking read so it sees committed rows after the wait.
    if not frappe.db.get_value("User", "Administrator", "name", for_update=True):
        return False
    # Native setup temporarily gives its candidate every non-excluded role.
    # Only another user's Course Owner grant can block first-owner enrollment.
    return not frappe.db.get_value(
        "Has Role",
        {"parenttype": "User", "role": "Course Owner",
         "parent": ["!=", candidate_user]},
        "name", for_update=True,
    )
