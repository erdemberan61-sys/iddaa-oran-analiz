import threading
import time
from kivy.app import App
from kivy.clock import Clock
from kivy.uix.widget import Widget
from kivy.utils import platform

import app as flask_app

if platform == "android":
    from jnius import autoclass
    from android.runnable import run_on_ui_thread

    WebView = autoclass("android.webkit.WebView")
    WebViewClient = autoclass("android.webkit.WebViewClient")
    PythonActivity = autoclass("org.kivy.android.PythonActivity")

    @run_on_ui_thread
    def create_webview():
        activity = PythonActivity.mActivity
        webview = WebView(activity)
        settings = webview.getSettings()
        settings.setJavaScriptEnabled(True)
        settings.setDomStorageEnabled(True)
        webview.setWebViewClient(WebViewClient())
        activity.setContentView(webview)
        webview.loadUrl("http://127.0.0.1:5000")

class IddaaAnalizApp(App):
    def build(self):
        t = threading.Thread(target=flask_app.start_server, daemon=True)
        t.start()
        if platform == "android":
            Clock.schedule_once(lambda dt: create_webview(), 1.2)
        return Widget()

if __name__ == "__main__":
    IddaaAnalizApp().run()
