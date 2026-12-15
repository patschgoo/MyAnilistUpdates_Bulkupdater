"""Silent in-app updates: hand the downloaded APK to Android's PackageInstaller.

On Android 12+ an update installs without asking, as long as OnHold installed
the previous version itself. The first update after installing from the
browser (or on older Android) still shows Android's confirm box once.
"""
import os

from android.app import PendingIntent
from android.content import BroadcastReceiver, Context, Intent
from android.content.pm import PackageInstaller
from android.net import Uri
from android.os import Build
from android.provider import Settings
from java import Override, jclass, jvoid, static_proxy

import onhold as oh

ACTION = "io.github.patschgoo.onhold_android.UPDATE_STATUS"


class UpdateReceiver(static_proxy(BroadcastReceiver)):
    @Override(jvoid, [Context, Intent])
    def onReceive(self, context, intent):
        status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        if status == PackageInstaller.STATUS_PENDING_USER_ACTION:
            confirm = intent.getParcelableExtra(Intent.EXTRA_INTENT)
            if confirm is not None:
                confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try:
                    context.startActivity(confirm)
                except Exception as e:
                    print(f"OnHold update: could not show the confirm box: {e}")
        elif status != PackageInstaller.STATUS_SUCCESS:
            msg = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)
            print(f"OnHold update failed ({status}): {msg}")
            try:
                os.remove(os.path.join(oh.HERE, "update_pending.json"))
            except OSError:
                pass


def install(activity, apk_path):
    """Install apk_path over this app. Raises oh.ApiError with a readable message."""
    pm = activity.getPackageManager()
    if not pm.canRequestPackageInstalls():
        settings = Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                          Uri.parse("package:" + activity.getPackageName()))
        settings.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        activity.startActivity(settings)
        raise oh.ApiError("Allow OnHold to install apps (the switch Android just opened), "
                          "then go back and tap Update again.")
    installer = pm.getPackageInstaller()
    params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
    params.setAppPackageName(activity.getPackageName())
    if Build.VERSION.SDK_INT >= 31:
        params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
    sid = installer.createSession(params)
    session = installer.openSession(sid)
    try:
        size = os.path.getsize(apk_path)
        out = session.openWrite("update.apk", 0, size)
        with open(apk_path, "rb") as f:
            while True:
                chunk = f.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
        session.fsync(out)
        out.close()
        flags = PendingIntent.FLAG_UPDATE_CURRENT
        if Build.VERSION.SDK_INT >= 31:
            flags |= PendingIntent.FLAG_MUTABLE
        receiver = jclass("onhold_android.update.UpdateReceiver")
        status = PendingIntent.getBroadcast(activity, sid, Intent(activity, receiver).setAction(ACTION), flags)
        session.commit(status.getIntentSender())
    except Exception:
        try:
            session.abandon()
        except Exception:
            pass
        raise
    finally:
        session.close()
        try:
            os.remove(apk_path)
        except OSError:
            pass
