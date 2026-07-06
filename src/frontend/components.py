from fasthtml.common import *

# Styling Headers matching Carbon design guidelines
HTML_HEADERS = (
    Link(rel="stylesheet", href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@300;400;600;700&display=swap"),
    Link(rel="stylesheet", href="https://fonts.googleapis.com/css2?family=Material+Symbols+Outlined:wght,FILL@100..700,0..1&display=swap"),
    Script(src="https://cdn.tailwindcss.com?plugins=forms,container-queries"),
    Script(src="https://unpkg.com/htmx.org@1.9.12"),
    Style("""
        body { font-family: 'IBM Plex Sans', sans-serif; background-color: #ffffff; color: #161616; margin: 0; }
        .material-symbols-outlined { font-variation-settings: 'FILL' 0, 'wght' 400, 'GRAD' 0, 'opsz' 24; vertical-align: middle; }
        ::-webkit-scrollbar { width: 6px; height: 6px; }
        ::-webkit-scrollbar-track { background: #f4f4f4; }
        ::-webkit-scrollbar-thumb { background: #c6c6c6; }
        ::-webkit-scrollbar-thumb:hover { background: #8d8d8d; }
        .carbon-table-row:nth-child(even) { background-color: #f4f4f4; }
        .carbon-table-row:hover { background-color: #e5e5e5; }
        .carbon-shadow { box-shadow: 0 2px 6px rgba(0,0,0,0.1); }
    """),
    Script("""
        tailwind.config = {
          darkMode: 'class',
          theme: {
            extend: {
              colors: {
                primary: '#0f62fe',
                error: '#da1e28',
                secondary: '#6f6f6f',
                'surface-container': '#f4f4f4',
                'outline-variant': '#e0e0e0',
                'on-background': '#161616',
                tertiary: '#198038',
              },
              borderRadius: {
                DEFAULT: '0rem',
              }
            }
          }
        }
    """)
)

def SideNavBar(active: str = "dashboards", user_info: dict = None):
    user_info = user_info or {}
    role = user_info.get("role", "User")
    email = user_info.get("email")
    tabs = [
        ("dashboards", "dashboard", "Dashboards", "/"),
        ("analytics", "leaderboard", "Analytics", "/history"),
        ("settings", "settings", "Settings", "/profile"),
    ]
    if role == "Admin":
        tabs.insert(2, ("stations", "radio", "Stations", "/admin/stations"))

    nav_items = []
    for tid, icon, label, url in tabs:
        is_act = active == tid
        cls = "flex items-center gap-3 p-4 " + ("text-primary font-semibold border-r-2 border-primary bg-surface-variant" if is_act else "text-secondary hover:bg-surface-variant")
        nav_items.append(A(Span(icon, cls="material-symbols-outlined"), Span(label, cls="text-sm"), cls=cls, href=url))

    return Aside(
        Div(
            Div(Span("radio", cls="material-symbols-outlined text-white text-xl"), cls="w-8 h-8 bg-primary flex items-center justify-center"),
            Div(H1("Carbon Analytics", cls="text-sm font-semibold text-on-surface leading-tight"), P("Radio Insights", cls="text-[9px] text-secondary")),
            cls="p-6 flex items-center gap-3 border-b border-outline-variant"
        ),
        Nav(*nav_items, cls="flex-1 mt-4"),
        Div(
            A(Span("help", cls="material-symbols-outlined"), Span("Help", cls="text-sm"), cls="text-secondary p-4 flex items-center gap-3 hover:bg-surface-variant", href="#"),
            A(Span("logout", cls="material-symbols-outlined text-error"), Span("Logout", cls="text-sm"), cls="text-secondary p-4 flex items-center gap-3 hover:bg-surface-variant", href="/logout") if email else A(Span("login", cls="material-symbols-outlined text-primary"), Span("Login", cls="text-sm"), cls="text-secondary p-4 flex items-center gap-3 hover:bg-surface-variant", href="/login"),
            cls="mt-auto border-t border-outline-variant"
        ),
        cls="h-screen w-64 fixed left-0 top-0 border-r border-outline-variant bg-surface flex flex-col z-50"
    )

def TopNavBar(user_name: str = "Guest", avatar_url: str = ""):
    return Header(
        Div(
            Span("search", cls="material-symbols-outlined text-secondary mr-3"),
            Input(type="text", placeholder="Search stations, tracks or artists...", cls="bg-transparent border-none text-sm focus:ring-0 w-64 placeholder:text-outline"),
            cls="flex items-center flex-1"
        ),
        cls="flex justify-between items-center h-12 w-full px-6 border-b border-outline-variant bg-surface sticky top-0 z-40"
    )

def LayoutWrapper(request, active_tab: str, title: str, user_info: dict, *content):
    is_hx = request.headers.get("hx-request") == "true"
    if is_hx:
        return Div(*content, cls="min-h-screen")
        
    user_info = user_info or {}
    name = user_info.get("full_name", "Guest")
    return Title(title), Html(
        Head(
            Meta(charset="utf-8"),
            Meta(name="viewport", content="width=device-width, initial-scale=1.0"),
            *HTML_HEADERS
        ),
        Body(
            SideNavBar(active_tab, user_info),
            Main(
                TopNavBar(name),
                Div(*content, id="main-canvas", cls="min-h-screen"),
                cls="pl-64 min-h-screen flex flex-col"
            ),
            cls="bg-background text-on-background"
        )
    )
