"""OnHold for Android: the same local app as on the PC, shown in a WebView.

The Python server (onhold_app.py) runs inside the app on 127.0.0.1. This file
only adds what a phone needs: your files live in the app's private storage,
MAL export files are picked with Android's file picker, import files are saved
to Downloads/OnHold, and outside links open in the phone's browser.
"""
import gzip
import json
import os
import threading
import time
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET

import toga
from toga.style import Pack

from java import jarray, jbyte, jclass

import onhold as oh
import onhold_app as ohapp

from . import update

Activity = jclass("android.app.Activity")
Color = jclass("android.graphics.Color")
Configuration = jclass("android.content.res.Configuration")
ContentValues = jclass("android.content.ContentValues")
Environment = jclass("android.os.Environment")
Intent = jclass("android.content.Intent")
MediaStore = jclass("android.provider.MediaStore")
OpenableColumns = jclass("android.provider.OpenableColumns")
Uri = jclass("android.net.Uri")
WindowInsetsControllerCompat = jclass("androidx.core.view.WindowInsetsControllerCompat")
# The page's background (--mist in app/index.html), light and dark.
PAGE_BG = {False: "#E8ECF2", True: "#12161F"}
SERVER_PORT = None


class OnHold(toga.App):
    def startup(self):
        home = str(self.paths.data)
        os.makedirs(home, exist_ok=True)
        oh.set_home(home)
        ohapp.ANDROID = True
        ohapp.UPDATED = ohapp.updated_note()
        ohapp.INSTALL_UPDATE = lambda path: update.install(self._impl.native, path)
        webbrowser.open = self.open_external  # sign-in pages open in the phone's browser

        # Android recreates the app (e.g. on rotation) in the same process: reuse the server.
        global SERVER_PORT
        if SERVER_PORT is None:
            for port in range(8770, 8790):
                try:
                    srv = ohapp.Server(("127.0.0.1", port), ohapp.Handler)
                    break
                except OSError:
                    continue
            else:
                raise RuntimeError("No free port for the OnHold server")
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            SERVER_PORT = port
        self.base = f"http://127.0.0.1:{SERVER_PORT}"
        print(f"OnHold server running at {self.base}")

        activity = self._impl.native
        # The smoke test starts the app with "--es diag 1" to get page measurements in the log.
        diag = activity.getIntent().getStringExtra("diag")
        self.web = toga.WebView(url=self.base + ("/?diag=1" if diag else "/"),
                                on_navigation_starting=self.navigate, style=Pack(flex=1))
        # Lay the page out at the phone's width like a browser does (it has a viewport tag),
        # instead of Android's zoomed-in default, with no pinch or double-tap zoom and the
        # app's own text size.
        settings = self.web._impl.native.getSettings()
        settings.setUseWideViewPort(True)
        settings.setLoadWithOverviewMode(True)
        settings.setSupportZoom(False)
        settings.setBuiltInZoomControls(False)
        settings.setTextZoom(100)

        self.main_window = toga.MainWindow(title=self.formal_name)
        self.main_window.content = self.web
        self.main_window.show()

        # The page has its own header: no Android title bar, and the system bars take the
        # page's colour (it follows the phone's dark mode).
        activity.getSupportActionBar().hide()
        night = (activity.getResources().getConfiguration().uiMode
                 & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
        window = activity.getWindow()
        window.setStatusBarColor(Color.parseColor(PAGE_BG[night]))
        window.setNavigationBarColor(Color.parseColor(PAGE_BG[night]))
        bars = WindowInsetsControllerCompat(window, window.getDecorView())
        bars.setAppearanceLightStatusBars(not night)
        bars.setAppearanceLightNavigationBars(not night)

        # Back goes back inside the page (closes a dialog, then the previous step);
        # on the first screen it closes the app.
        back = getattr(self._impl, "back_callback", None)
        if back is not None:
            self._impl.android_handleOnBackPressed = self.on_back
            back.setEnabled(True)

    def on_back(self):
        async def go():
            handled = await self.web.evaluate_javascript("typeof onBack === 'function' && onBack()")
            if not handled:
                self._impl.native.finish()
        self.loop.create_task(go())

    # ------------------------------------------------------------------ links
    def navigate(self, widget, url, **kwargs):
        if url.startswith(self.base):
            path = urllib.parse.urlparse(url).path
            if path.startswith("/files/"):
                self.save_download(os.path.basename(urllib.parse.unquote(path)))
                return False
            if path == "/android/pick-export":
                self.pick_export()
                return False
            return True
        if url.startswith(("http://", "https://")):
            self.open_external(url)
        return False

    def open_external(self, url, *args, **kwargs):
        def go():
            intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            self._impl.native.startActivity(intent)
        self.loop.call_soon_threadsafe(go)
        return True

    def toast(self, msg, bad=False):
        self.web.evaluate_javascript(f"toast({json.dumps(msg)}, {'true' if bad else 'false'})")

    # -------------------------------------------- import files -> Downloads
    def save_download(self, name):
        if not any(f["name"] == name for f in ohapp.list_files()):
            return self.toast("File not found.", True)
        try:
            with open(os.path.join(oh.HERE, name), "rb") as f:
                data = f.read()
            resolver = self._impl.native.getContentResolver()
            values = ContentValues()
            values.put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            values.put(MediaStore.MediaColumns.MIME_TYPE, "text/xml")
            values.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/OnHold")
            uri = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values)
            out = resolver.openOutputStream(uri)
            out.write(data)
            out.close()
            self.toast(f"Saved {name} to Downloads/OnHold")
        except Exception as e:
            self.toast(f"Could not save {name}: {e}", True)

    # ------------------------------------------------ MAL export file picker
    def pick_export(self):
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("*/*")
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, True)
        self._impl.start_activity(intent, on_complete=self.picked)

    def picked(self, code, data):
        if code != Activity.RESULT_OK or data is None:
            return
        uris = []
        clip = data.getClipData()
        if clip is not None:
            uris = [clip.getItemAt(i).getUri() for i in range(clip.getItemCount())]
        elif data.getData() is not None:
            uris = [data.getData()]
        saved, bad = [], []
        for uri in uris:
            name = self.display_name(uri) or "export.xml"
            try:
                raw = self.read_uri(uri)
                kind = export_kind(raw)
                if not kind:
                    bad.append(name)
                    continue
                gz = raw[:2] == b"\x1f\x8b"
                target = f"{kind}list_{int(time.time())}_picked.xml" + (".gz" if gz else "")
                # keep one export per kind, so the newest pick is used
                for old in os.listdir(oh.HERE):
                    if old.startswith(f"{kind}list") and "_picked" in old:
                        os.remove(os.path.join(oh.HERE, old))
                with open(os.path.join(oh.HERE, target), "wb") as f:
                    f.write(raw)
                saved.append(kind)
            except Exception as e:
                bad.append(f"{name} ({e})")
        if saved:
            self.toast("MAL " + " and ".join(saved) + " list ready")
        if bad:
            self.toast("Not a MyAnimeList export: " + ", ".join(bad), True)

    def display_name(self, uri):
        cursor = self._impl.native.getContentResolver().query(uri, None, None, None, None)
        if cursor is None:
            return None
        try:
            idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            return cursor.getString(idx) if idx >= 0 and cursor.moveToFirst() else None
        finally:
            cursor.close()

    def read_uri(self, uri):
        stream = self._impl.native.getContentResolver().openInputStream(uri)
        buf = jarray(jbyte)(65536)
        chunks = []
        try:
            while True:
                n = stream.read(buf)
                if n < 0:
                    break
                chunks.append(bytes(buf)[:n])
        finally:
            stream.close()
        return b"".join(chunks)


def export_kind(raw):
    """'anime' or 'manga' for a MyAnimeList export file (plain or .gz), else None."""
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        root = ET.fromstring(raw)
    except Exception:
        return None
    if root.tag != "myanimelist":
        return None
    if root.find("anime") is not None:
        return "anime"
    if root.find("manga") is not None:
        return "manga"
    t = (root.findtext("myinfo/user_export_type") or "").strip()
    return {"1": "anime", "2": "manga"}.get(t)


def main():
    return OnHold("OnHold", "io.github.patschgoo.onhold")
