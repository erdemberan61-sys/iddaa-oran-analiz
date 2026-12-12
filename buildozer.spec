[app]
title = Iddaa Oran Analiz
package.name = iddaaorananaliz
package.domain = org.erdem
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,db
icon.filename = %(source.dir)s/icon.png
version = 1.0
requirements = python3==3.11.6,hostpython3==3.11.6,kivy==2.3.0,flask,jinja2,werkzeug,itsdangerous,click,blinker,markupsafe,requests,urllib3,certifi,charset-normalizer,idna,pyjnius
orientation = portrait
fullscreen = 0
android.permissions = INTERNET,ACCESS_NETWORK_STATE
android.api = 33
android.minapi = 21
android.ndk = 25b
android.build_tools = 34.0.0
android.accept_sdk_license = True
android.archs = arm64-v8a

[buildozer]
log_level = 2
warn_on_root = 1
