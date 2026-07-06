from fasthtml.common import *
from ..database.db_client import DatabaseClient
from .components import LayoutWrapper

db = DatabaseClient()

async def ProfileView(request, message: str = "", user_info: dict = None):
    user_info = user_info or {}
    user = await db.get_user_by_email(user_info.get("sub", ""))
    if not user:
        return LayoutWrapper(request, "settings", "Profile | Carbon", user_info, Div("User profile not found", cls="p-8 text-center text-error"))

    msg_box = Div(message, cls="bg-green-50 text-tertiary text-xs p-3 mb-6 border border-tertiary") if message else ""

    # Timezones list
    timezones = ["Europe/Athens", "UTC", "GMT", "Europe/London", "America/New_York"]
    tz_options = [Option(tz, value=tz, selected=(user.get("timezone") == tz)) for tz in timezones]

    # Roles list
    roles = ["Music Enthusiast", "Industry Professional", "Station Manager", "Admin"]
    role_options = [Option(r, value=r, selected=(user.get("role") == r)) for r in roles]

    content = [
        Div(
            H2("Profile Settings", cls="text-3xl font-light text-on-surface"),
            P("Manage your identity, professional workspace and security preferences.", cls="text-xs text-secondary mt-1"),
            cls="mb-8"
        ),
        msg_box,
        Form(
            # Grid container
            Div(
                # Column 1: Personal Info
                Div(
                    H3("Personal Information", cls="text-[10px] font-bold uppercase tracking-widest text-secondary mb-4 pb-2 border-b border-outline-variant"),
                    Div(
                        Label("Full Name", _for="full_name", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Input(type="text", id="full_name", name="full_name", value=user.get("full_name"), required=True, cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-4"
                    ),
                    Div(
                        Label("Email Address", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Input(type="email", value=user.get("email"), disabled=True, cls="w-full bg-slate-100 border-b-2 border-slate-200 p-2.5 text-sm cursor-not-allowed text-secondary"),
                        cls="mb-4"
                    ),
                    Div(
                        Label("Professional Role", _for="role", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Select(*role_options, id="role", name="role", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-4"
                    ),
                    Div(
                        Label("Timezone", _for="timezone", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Select(*tz_options, id="timezone", name="timezone", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-4"
                    ),
                    cls="col-span-12 lg:col-span-6 space-y-4"
                ),
                # Column 2: Socials & Security
                Div(
                    H3("Social Integration", cls="text-[10px] font-bold uppercase tracking-widest text-secondary mb-4 pb-2 border-b border-outline-variant"),
                    Div(
                        Label("X (Twitter) Profile", _for="social_x", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Input(type="text", id="social_x", name="social_x", value=user.get("social_x", ""), placeholder="e.g. twitter_handle", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-4"
                    ),
                    Div(
                        Label("Facebook Profile", _for="social_facebook", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Input(type="text", id="social_facebook", name="social_facebook", value=user.get("social_facebook", ""), placeholder="e.g. facebook_profile", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-4"
                    ),
                    Div(
                        Label("Instagram Profile", _for="social_instagram", cls="block text-xs font-semibold text-slate-600 mb-1"),
                        Input(type="text", id="social_instagram", name="social_instagram", value=user.get("social_instagram", ""), placeholder="e.g. instagram_username", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                        cls="mb-6"
                    ),
                    H3("Security & Privacy", cls="text-[10px] font-bold uppercase tracking-widest text-secondary mb-4 pb-2 border-b border-outline-variant"),
                    Div(
                        Label(
                            Input(type="checkbox", name="mfa_enabled", value="1", checked=bool(user.get("mfa_enabled")), cls="rounded-none border-outline bg-surface text-primary focus:ring-primary h-4 w-4"),
                            Span("Enable Multi-Factor Authentication (MFA)", cls="text-xs font-semibold text-slate-600"),
                            cls="flex items-center gap-3 cursor-pointer"
                        ),
                        cls="mb-4"
                    ),
                    cls="col-span-12 lg:col-span-6 space-y-4"
                ),
                cls="grid grid-cols-12 gap-8"
            ),
            # Save button bar
            Div(
                Button("Save Settings", type="submit", cls="bg-primary text-white py-3 px-6 text-sm font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
                cls="mt-8 border-t border-outline-variant pt-6 flex justify-end"
            ),
            method="post", action="/profile", hx_post="/profile", hx_target="#main-canvas"
        )
    ]
    return LayoutWrapper(request, "settings", "Profile | Carbon", user_info, Div(*content, cls="p-8"))
