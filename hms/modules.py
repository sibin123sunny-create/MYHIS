"""Application modules, their side menus, and per-user module access.

Each user has a list of modules (users.modules); administrators get every module.
A page belongs to the module of its blueprint (BLUEPRINT_MODULE); opening a page of a
module the user doesn't have returns 403.
"""
from flask import abort, g, request

MODULES = {
    "front_office": {
        "title": "Front Office",
        "desc": "Patient registration and appointments",
        "icon": "🏥",
        "menu": [
            {"label": "Dashboard", "endpoint": "dashboard.front_office"},
            {"label": "Patient Registration", "endpoint": "patients.index", "blueprints": ["patients"]},
            {"label": "Appointment", "endpoint": "appointments.index", "blueprints": ["appointments"]},
        ],
    },
    "master": {
        "title": "Master",
        "desc": "Settings, departments and clinics",
        "icon": "🗂",
        "menu": [
            {"label": "Settings", "endpoint": "settings.fields", "blueprints": ["settings"],
             "children": [{"label": "Registration fields", "endpoint": "settings.fields"},
                          {"label": "Dropdown lists", "endpoint": "settings.lookups"}]},
            {"label": "Department", "endpoint": "master.departments", "endpoints": ["master.departments"]},
            {"label": "Clinics (Specialty)", "endpoint": "master.clinics", "endpoints": ["master.clinics"]},
        ],
    },
    "personnel": {
        "title": "Personnel",
        "desc": "Doctors, staff and user accounts",
        "icon": "👥",
        "menu": [
            {"label": "Doctors", "endpoint": "doctors.index", "blueprints": ["doctors"]},
            {"label": "Users", "endpoint": "users.index", "blueprints": ["users"]},
        ],
    },
}

BLUEPRINT_MODULE = {
    "patients": "front_office", "appointments": "front_office",
    "settings": "master", "master": "master",
    "doctors": "personnel", "users": "personnel",
}

# Single pages that belong to a module although their blueprint doesn't.
ENDPOINT_MODULE = {"dashboard.front_office": "front_office"}

USER_TYPES =["Doctor", "Non MD", "Nurse", "Normal User"]


def user_modules(user):
    if user is None:
        return []
    if user["role"] == "admin":
        return list(MODULES)
    have = set((user["modules"] or "").split(","))
    return [m for m in MODULES if m in have]


def has_module(module):
    return module in user_modules(g.get("user"))


def current_module():
    return ENDPOINT_MODULE.get(request.endpoint or "") or BLUEPRINT_MODULE.get(request.blueprint or "")


def menu_item_active(item):
    if request.endpoint in item.get("endpoints", []):
        return True
    if request.endpoint == item["endpoint"]:
        return True
    return (request.blueprint or "") in item.get("blueprints", [])


def enforce_module_access():
    """before_request hook: block pages of modules the signed-in user doesn't have."""
    module = current_module()
    if module and g.get("user") is not None and not has_module(module):
        abort(403)


def register(app):
    app.before_request(enforce_module_access)

    @app.context_processor
    def inject():
        return {
            "MODULES": MODULES,
            "my_modules": user_modules(g.get("user")),
            "cur_module": current_module(),
            "has_module": has_module,
            "menu_item_active": menu_item_active,
        }
