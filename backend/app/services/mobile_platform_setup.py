#!/usr/bin/env python3
"""Adds what a generated Flutter app needs to its Android and iOS platform projects.

The platform publishes this file to .github/asf/platform_setup.py in the customer's repository; the mobile build
workflow runs it inside the Flutter app folder after `flutter create`. It uses only the Python standard library.

  android: adds INTERNET (Flutter's template only has it in debug builds), the permissions the app's packages need,
           and anything the app declares in platform/android_manifest_additions.xml (permissions, <application>
           children such as services and receivers, and intent filters for the main activity). Permissions that
           Google Play only allows for default SMS, phone or assistant apps are removed unless
           ASF_ALLOW_RESTRICTED_PERMISSIONS=true, because Play rejects apps that request them otherwise.
  ios:     adds the usage descriptions the app's packages need and the keys in platform/ios_info_plist.json.

  pubspec: run before `flutter create`: adds a Dart SDK constraint when it is missing (Dart 3 refuses a pubspec
           without one) and creates asset folders that pubspec.yaml lists but that do not exist yet.

Usage: platform_setup.py pubspec|android|ios [app_dir]
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import sys
import xml.etree.ElementTree as ET

ANDROID = "http://schemas.android.com/apk/res/android"
TOOLS = "http://schemas.android.com/tools"
NAME = f"{{{ANDROID}}}name"
P = "android.permission."

# package in pubspec.yaml -> Android permissions it needs at runtime
PACKAGE_PERMISSIONS = {
    ("image_picker", "camera"): ["CAMERA"],
    ("livekit_client", "flutter_webrtc", "agora_rtc_engine", "jitsi_meet_flutter_sdk"): [
        "CAMERA", "RECORD_AUDIO", "MODIFY_AUDIO_SETTINGS", "ACCESS_NETWORK_STATE", "CHANGE_NETWORK_STATE",
        "BLUETOOTH_CONNECT", "WAKE_LOCK"],
    ("flutter_local_notifications", "awesome_notifications", "firebase_messaging"): [
        "POST_NOTIFICATIONS", "RECEIVE_BOOT_COMPLETED", "VIBRATE"],
    ("geolocator", "location"): ["ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION"],
    ("speech_to_text", "record"): ["RECORD_AUDIO"],
    ("flutter_background",): ["FOREGROUND_SERVICE", "POST_NOTIFICATIONS"],
}
CALL_PACKAGES = {"livekit_client", "flutter_webrtc", "agora_rtc_engine", "jitsi_meet_flutter_sdk"}
# Android 10+ closes an app that captures the screen without a running media-projection foreground service.
SCREEN_SHARE_SERVICE = "de.julianassmann.flutter_background.IsolateHolderService"
# Google Play: only default SMS / phone / assistant handlers (or approved exceptions) may request these.
RESTRICTED = {"READ_SMS", "RECEIVE_SMS", "SEND_SMS", "RECEIVE_MMS", "RECEIVE_WAP_PUSH", "READ_CALL_LOG",
              "WRITE_CALL_LOG", "PROCESS_OUTGOING_CALLS", "READ_ICC_SMS", "QUERY_ALL_PACKAGES",
              "MANAGE_EXTERNAL_STORAGE", "REQUEST_INSTALL_PACKAGES"}

IOS_USAGE = {
    ("image_picker", "camera"): {"NSCameraUsageDescription": "Take a photo to capture data",
                                 "NSPhotoLibraryUsageDescription": "Choose a photo to capture data"},
    ("livekit_client", "flutter_webrtc", "agora_rtc_engine", "jitsi_meet_flutter_sdk"): {
        "NSCameraUsageDescription": "Your camera is used for video in meetings",
        "NSMicrophoneUsageDescription": "Your microphone is used for audio in meetings",
        "UIBackgroundModes": ["audio", "voip"]},
    ("speech_to_text", "record"): {"NSMicrophoneUsageDescription": "Your microphone is used to record audio",
                                   "NSSpeechRecognitionUsageDescription": "Speech is turned into text"},
    ("geolocator", "location"): {"NSLocationWhenInUseUsageDescription": "Your location is used by this app"},
}


def packages(app_dir: str) -> set[str]:
    text = open(os.path.join(app_dir, "pubspec.yaml"), encoding="utf-8").read()
    return set(re.findall(r"^\s{2,}([a-z0-9_]+):", text, re.M))


def pubspec(app_dir: str) -> list[str]:
    path = os.path.join(app_dir, "pubspec.yaml")
    text = open(path, encoding="utf-8").read()
    notes = []
    if not re.search(r"^environment:\s*\n(\s+.*\n)*?\s+sdk:", text, re.M):
        if re.search(r"^environment:", text, re.M):
            text = re.sub(r"^environment:[ \t]*\n", "environment:\n  sdk: '>=3.3.0 <4.0.0'\n", text, count=1, flags=re.M)
        else:
            text = re.sub(r"^(name:.*\n)", r"\1environment:\n  sdk: '>=3.3.0 <4.0.0'\n", text, count=1, flags=re.M)
        open(path, "w", encoding="utf-8").write(text)
        notes.append("added Dart SDK constraint")
    if os.path.isdir(os.path.join(app_dir, "test")) and not re.search(r"^\s+flutter_test:", text, re.M):
        if re.search(r"^dev_dependencies:[ \t]*$", text, re.M):
            text = re.sub(r"^dev_dependencies:[ \t]*\n", "dev_dependencies:\n  flutter_test:\n    sdk: flutter\n", text,
                          count=1, flags=re.M)
        else:
            text = text.rstrip("\n") + "\n\ndev_dependencies:\n  flutter_test:\n    sdk: flutter\n"
        open(path, "w", encoding="utf-8").write(text)
        notes.append("added flutter_test for the app's tests")
    in_assets = False
    for line in text.splitlines():
        if re.match(r"^\s+assets:\s*$", line):
            in_assets = True
            continue
        if in_assets:
            m = re.match(r"^\s+-\s+['\"]?([^'\"#]+?)['\"]?\s*$", line)
            if not m:
                in_assets = False
                continue
            asset = m.group(1)
            target = os.path.join(app_dir, asset)
            if asset.endswith("/") and not os.path.isdir(target):
                os.makedirs(target, exist_ok=True)
                open(os.path.join(target, ".gitkeep"), "w").close()
                notes.append(f"created missing asset folder {asset}")
            elif not asset.endswith("/") and not os.path.exists(target):
                notes.append(f"removed missing asset {asset}")
                text = text.replace(line + "\n", "")
                open(path, "w", encoding="utf-8").write(text)
    notes += self_imports(app_dir, text)
    return notes


def self_imports(app_dir: str, pubspec_text: str) -> list[str]:
    """Imports of the app's own files under another package name (package:kalandurai_mobile/... when the pubspec
    says name: kalandurai) break the whole build. Point them at the real name when the file exists under lib/."""
    m = re.search(r"^name:\s*([a-z0-9_]+)", pubspec_text, re.M)
    lib = os.path.join(app_dir, "lib")
    if not m or not os.path.isdir(lib):
        return []
    name, fixed = m.group(1), 0
    pat = re.compile(r"(['\"])package:([a-z0-9_]+)/([^'\"]+\.dart)\1")
    for root, _dirs, files in os.walk(app_dir):
        if any(part in root for part in ("/build", "/.dart_tool", "/android", "/ios")):
            continue
        for fn in files:
            if not fn.endswith(".dart"):
                continue
            fp = os.path.join(root, fn)
            src = open(fp, encoding="utf-8").read()

            def repl(mm: re.Match) -> str:
                nonlocal fixed
                pkg, rel = mm.group(2), mm.group(3)
                if pkg != name and os.path.isfile(os.path.join(lib, rel)):
                    fixed += 1
                    return f"{mm.group(1)}package:{name}/{rel}{mm.group(1)}"
                return mm.group(0)

            new = pat.sub(repl, src)
            if new != src:
                open(fp, "w", encoding="utf-8").write(new)
    return [f"pointed {fixed} import(s) of the app's own files at package:{name}"] if fixed else []


def _short(perm: str) -> str:
    return perm[len(P):] if perm.startswith(P) else perm


def _canon(el: ET.Element) -> str:
    """Whitespace-insensitive form of an element, so that running the setup twice adds nothing twice."""
    return re.sub(r">\s+<", "><", ET.tostring(el, encoding="unicode").strip())


def android(app_dir: str, allow_restricted: bool = False) -> list[str]:
    ET.register_namespace("android", ANDROID)
    ET.register_namespace("tools", TOOLS)
    path = os.path.join(app_dir, "android/app/src/main/AndroidManifest.xml")
    tree = ET.parse(path)
    root = tree.getroot()
    app = root.find("application")
    notes: list[str] = []
    have = {e.get(NAME) for e in root.findall("uses-permission")}
    wanted = ["INTERNET"]
    deps = packages(app_dir)
    for names, perms in PACKAGE_PERMISSIONS.items():
        if deps & set(names):
            wanted += perms

    extra_path = os.path.join(app_dir, "platform/android_manifest_additions.xml")
    extra = ET.parse(extra_path).getroot() if os.path.exists(extra_path) else None
    extra_perms: list[ET.Element] = []
    if extra is not None:
        for el in extra:
            if el.tag in ("uses-permission", "uses-feature", "queries"):
                extra_perms.append(el)

    def add_permission(el: ET.Element) -> None:
        name = el.get(NAME, "")
        if el.tag == "uses-permission" and _short(name) in RESTRICTED and not allow_restricted:
            notes.append(f"removed {name}: Google Play only allows it for default SMS, phone or assistant apps")
            return
        if el.tag == "uses-permission" and name in have:
            return
        root.insert(list(root).index(app), el)
        if el.tag == "uses-permission":
            have.add(name)
            notes.append(f"added {name}")

    for short in dict.fromkeys(wanted):
        el = ET.Element("uses-permission", {NAME: P + short})
        add_permission(el)
    for el in extra_perms:
        add_permission(el)

    screen_share = "flutter_background" in deps and bool(deps & CALL_PACKAGES)
    if screen_share:
        add_permission(ET.Element("uses-permission", {NAME: P + "FOREGROUND_SERVICE_MEDIA_PROJECTION"}))

    if extra is not None:
        for section in extra:
            if section.tag == "application":
                existing = {(c.tag, c.get(NAME)) for c in app}
                for child in section:
                    if (child.tag, child.get(NAME)) not in existing:
                        app.append(child)
                        notes.append(f"added <{child.tag}> {child.get(NAME, '')}".rstrip())
            elif section.tag == "main-activity":
                main = next((a for a in app.findall("activity") if (a.get(NAME) or "").endswith("MainActivity")), None)
                if main is None:
                    raise SystemExit("MainActivity not found in AndroidManifest.xml")
                present = {_canon(c) for c in main}
                for child in section:
                    if _canon(child) not in present:
                        main.append(child)
                        notes.append(f"added <{child.tag}> to MainActivity")
    if screen_share:
        svc = next((c for c in app.findall("service") if c.get(NAME) == SCREEN_SHARE_SERVICE), None)
        if svc is None:
            svc = ET.SubElement(app, "service", {NAME: SCREEN_SHARE_SERVICE, f"{{{ANDROID}}}exported": "false"})
            notes.append("added the screen-share foreground service")
        if "mediaProjection" not in (svc.get(f"{{{ANDROID}}}foregroundServiceType") or ""):
            svc.set(f"{{{ANDROID}}}foregroundServiceType", "mediaProjection")
            notes.append("set the screen-share service type to mediaProjection")
    ET.indent(tree, space="    ")
    tree.write(path, encoding="utf-8", xml_declaration=False)
    return notes


def ios(app_dir: str) -> list[str]:
    path = os.path.join(app_dir, "ios/Runner/Info.plist")
    with open(path, "rb") as f:
        plist = plistlib.load(f)
    notes: list[str] = []
    deps = packages(app_dir)
    wanted: dict = {}
    for names, keys in IOS_USAGE.items():
        if deps & set(names):
            for k, v in keys.items():
                if isinstance(v, list):
                    wanted.setdefault(k, [])
                    wanted[k] += [x for x in v if x not in wanted[k]]
                else:
                    wanted.setdefault(k, v)
    extra_path = os.path.join(app_dir, "platform/ios_info_plist.json")
    extra = json.load(open(extra_path, encoding="utf-8")) if os.path.exists(extra_path) else {}
    for source, override in ((wanted, False), (extra, True)):  # the app's own keys win over package defaults
        for k, v in source.items():
            if isinstance(v, list):
                cur = plist.get(k, [])
                new = [x for x in v if x not in cur]
                if not new:
                    continue
                plist[k] = cur + new
            elif k in plist and (not override or plist[k] == v):
                continue
            else:
                plist[k] = v
            notes.append(f"set {k}")
    with open(path, "wb") as f:
        plistlib.dump(plist, f)
    return notes


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else ""
    where = sys.argv[2] if len(sys.argv) > 2 else "."
    if target == "pubspec":
        out = pubspec(where)
    elif target == "android":
        out = android(where, os.environ.get("ASF_ALLOW_RESTRICTED_PERMISSIONS", "").lower() == "true")
    elif target == "ios":
        out = ios(where)
    else:
        raise SystemExit(__doc__)
    for line in out:
        print(("::warning::" if line.startswith("removed") else "") + line)
