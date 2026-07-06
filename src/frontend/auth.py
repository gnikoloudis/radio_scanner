from fasthtml.common import *

def AuthLayout(title: str, *content):
    """Layout shell specifically for login/signup/reset pages."""
    return Html(
        Head(
            Meta(charset="utf-8"),
            Meta(name="viewport", content="width=device-width, initial-scale=1.0"),
            Title(title),
            Link(rel="stylesheet", href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@300;400;600;700&display=swap"),
            Script(src="https://cdn.tailwindcss.com?plugins=forms"),
            Style("body { font-family: 'IBM Plex Sans', sans-serif; background-color: #ffffff; color: #161616; }"),
            Script("tailwind.config = { theme: { extend: { colors: { primary: '#0f62fe', error: '#da1e28' } } } }")
        ),
        Body(
            Div(
                Div(
                    H2("Greek Radio Analytics", cls="text-2xl font-light mb-1"),
                    P("Productive Clarity Workspace", cls="text-xs text-slate-500 mb-8 border-b pb-4"),
                    *content,
                    cls="w-full max-w-md bg-slate-50 p-8 border border-slate-200"
                ),
                cls="min-h-screen flex items-center justify-center p-4 bg-white"
            )
        )
    )

def LoginView(error: str = None):
    err_box = Div(error, cls="bg-red-50 text-error text-xs p-3 mb-4 border border-error") if error else ""
    return AuthLayout(
        "Login | Carbon Analytics",
        err_box,
        Form(
            Div(
                Label("Email address", _for="email", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="email", id="email", name="email", required=True, placeholder="name@domain.com", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-4"
            ),
            Div(
                Label("Password", _for="password", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="password", id="password", name="password", required=True, placeholder="••••••••", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-6"
            ),
            Button("Log In", type="submit", cls="w-full bg-primary text-white py-3 text-sm font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
            method="post", action="/login"
        ),
        Div(
            A("Need an account? Register", href="/register", cls="text-xs text-primary hover:underline"),
            A("Forgot Password?", href="/reset", cls="text-xs text-slate-500 hover:underline"),
            cls="flex justify-between mt-6"
        )
    )

def RegisterView(error: str = None):
    err_box = Div(error, cls="bg-red-50 text-error text-xs p-3 mb-4 border border-error") if error else ""
    return AuthLayout(
        "Register | Carbon Analytics",
        err_box,
        Form(
            Div(
                Label("Full Name", _for="full_name", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="text", id="full_name", name="full_name", required=True, placeholder="Alexander Director", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-4"
            ),
            Div(
                Label("Email address", _for="email", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="email", id="email", name="email", required=True, placeholder="name@domain.com", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-4"
            ),
            Div(
                Label("Password", _for="password", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="password", id="password", name="password", required=True, placeholder="•••••••• (min 6 chars)", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-4"
            ),
            Div(
                Label("Professional Role", _for="role", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Select(
                    Option("Music Enthusiast", value="Music Enthusiast"),
                    Option("Industry Professional", value="Industry Professional"),
                    Option("Station Manager", value="Station Manager"),
                    id="role", name="role", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"
                ),
                cls="mb-6"
            ),
            Button("Create Account", type="submit", cls="w-full bg-primary text-white py-3 text-sm font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
            method="post", action="/register"
        ),
        Div(A("Already have an account? Log in", href="/login", cls="text-xs text-primary hover:underline"), cls="mt-6 text-center")
    )

def ResetView(message: str = None, error: str = None):
    msg_box = Div(message, cls="bg-green-50 text-tertiary text-xs p-3 mb-4 border border-tertiary") if message else ""
    err_box = Div(error, cls="bg-red-50 text-error text-xs p-3 mb-4 border border-error") if error else ""
    return AuthLayout(
        "Reset Password | Carbon Analytics",
        msg_box, err_box,
        Form(
            Div(
                Label("Registered Email", _for="email", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="email", id="email", name="email", required=True, placeholder="name@domain.com", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-4"
            ),
            Div(
                Label("New Password", _for="new_password", cls="block text-xs font-semibold text-slate-600 mb-1"),
                Input(type="password", id="new_password", name="new_password", required=True, placeholder="••••••••", cls="w-full bg-white border-b-2 border-slate-300 p-2.5 text-sm focus:border-primary focus:ring-0"),
                cls="mb-6"
            ),
            Button("Update Password", type="submit", cls="w-full bg-primary text-white py-3 text-sm font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
            method="post", action="/reset"
        ),
        Div(A("Back to Login", href="/login", cls="text-xs text-slate-500 hover:underline"), cls="mt-6 text-center")
    )
