#!/usr/bin/env python3
"""Build Gem Garden's bilingual, tracker-free public pages and offline documents.

The normal build uses only the Python standard library. --prepare-assets uses
the existing art environment (Pillow/fontTools); it never changes game assets.
Nothing is deployed. Assets/ is written only with explicit --sync-unity.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
from html.parser import HTMLParser
import ipaddress
import json
from pathlib import Path
import plistlib
import re
import shutil
import sys
from datetime import date
from urllib.parse import quote, urlsplit, unquote
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "PublicSite"
PAGE_IDS = ("home", "privacy", "terms", "support", "account-deletion", "credits")
LANGUAGES = ("en", "ar")
PROFILES = ("offline-default", "firebase-rankings", "offline-ads")
OVERLAYS = {"firebase-rankings": "firebase-rankings.json", "offline-ads": "offline-ads.json"}
ADMOB_PUBLISHER = re.compile(r"pub-[0-9]{16}")
SERVICE_NAMES = ("unityGamingServices", "gameCenter", "firebase", "analytics", "crashUploads", "rewardedAds", "inAppPurchases")
FIREBASE_CHECKS = ("nativeConfiguration", "deployment", "appCheck", "deletionWorkflow", "retention", "platformLogs", "backups", "inactiveAccounts", "externalDeletion")
TOKENS = {"appVersion", "publisherName", "effectiveDate", "supportContact", "supportRetention", "hostingStatement", "audienceStatement", "jurisdiction", "governingLaw", "firebaseRegion", "firebaseLogs", "firebaseBackups", "firebaseInactiveAccounts", "firebaseDeletionResponse"}
CSP = "default-src 'none'; script-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; connect-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
OFFICIAL_LINKS = (
    ("GitHub hosting privacy", "خصوصية الاستضافة لدى GitHub", "https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement"),
    ("Apple privacy", "خصوصية Apple", "https://www.apple.com/legal/privacy/"),
    ("Unity privacy", "خصوصية Unity", "https://unity.com/legal/privacy-policy"),
    ("Firebase privacy and security", "الخصوصية والأمان في Firebase", "https://firebase.google.com/support/privacy"),
    ("Apple standard app license", "ترخيص التطبيقات القياسي من Apple", "https://www.apple.com/legal/internet-services/itunes/dev/stdeula/"),
)


class ValidationError(ValueError):
    pass


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def placeholder(value):
    if not isinstance(value, str) or not value.strip():
        return True
    return bool(re.search(r"(?:\b(?:todo|tbd|placeholder|your company|your name|your domain|example)\b|\{\{|\[insert)", value, re.I))


def valid_https(value):
    if placeholder(value):
        return False
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").rstrip(".").lower()
        if len(host) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",label) for label in host.split(".")):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            pass
        if not re.search(r"\.(?:[a-z]{2,}|xn--[a-z0-9-]+)$",host):
            return False
        return (parsed.scheme == "https" and bool(host) and "." in host and
                not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and
                not any(host == x or host.endswith("." + x) for x in ("localhost", "local", "internal", "home", "lan", "invalid", "test", "example", "example.com", "example.org", "example.net")) and
                not re.search(r"\s", value) and parsed.port in (None, 443))
    except ValueError:
        return False


def valid_email(value):
    if placeholder(value) or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value):
        return False
    local,domain=value.rsplit("@",1)
    return len(local)<=64 and not local.startswith(".") and not local.endswith(".") and ".." not in local and valid_https("https://" + domain)


def validate_config(config):
    """Return release blockers. Preview builds intentionally keep these visible."""
    errors = []
    if config.get("schemaVersion") != 1:
        errors.append("publisher.schemaVersion must be 1")
    profile = config.get("releaseProfile")
    if profile not in PROFILES:
        errors.append("releaseProfile must be offline-default, firebase-rankings or offline-ads")
    for field in ("appVersion", "publisherName", "audienceStatementEn", "audienceStatementAr", "hostingProvider", "hostingDescriptionEn", "hostingDescriptionAr"):
        if placeholder(config.get(field)):
            errors.append(f"{field} is required and must not be a placeholder")
    if not valid_email(config.get("supportEmail", "")):
        errors.append("supportEmail must be a real, monitored email address")
    if not valid_https(config.get("baseUrl", "")):
        errors.append("baseUrl must be an owned HTTPS URL, without query or fragment")
    try:
        date.fromisoformat(config.get("effectiveDate", ""))
    except (ValueError, TypeError):
        errors.append("effectiveDate must be the confirmed YYYY-MM-DD publication date")
    age = config.get("minimumAge")
    if isinstance(age, bool) or not isinstance(age, int) or not 0 <= age <= 18:
        errors.append("minimumAge must be a confirmed integer from 0 to 18")
    if not isinstance(config.get("childrenAudience"), bool):
        errors.append("childrenAudience must be an explicit true/false audience decision")
    jurisdiction_mode = config.get("jurisdictionMode", "specified")
    if jurisdiction_mode not in ("specified", "applicable-law"):
        errors.append("jurisdictionMode must be specified or applicable-law")
    elif jurisdiction_mode == "specified" and placeholder(config.get("jurisdiction")):
        errors.append("jurisdiction is required and must not be a placeholder when naming governing law")
    elif jurisdiction_mode == "applicable-law" and config.get("jurisdiction"):
        errors.append("jurisdiction must be empty for the neutral applicable-law clause")
    support_mode = config.get("supportRetentionMode", "fixed-days")
    hosting_mode = config.get("hostingRetentionMode", "fixed-days")
    for mode, field, choices in ((support_mode, "supportRetentionMode", ("fixed-days", "purpose-limited")), (hosting_mode, "hostingRetentionMode", ("fixed-days", "provider-managed"))):
        if mode not in choices:
            errors.append(f"{field} must be one of: {', '.join(choices)}")
    for mode, field in ((support_mode, "supportRetentionDays"), (hosting_mode, "hostingLogRetentionDays")):
        value = config.get(field)
        if mode == "fixed-days":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3650:
                errors.append(f"{field} must be a confirmed integer from 0 to 3650")
        elif value is not None:
            errors.append(f"{field} must be null when an exact period is not specified")
    if support_mode == "purpose-limited":
        for language in ("En", "Ar"):
            if placeholder(config.get("supportRetentionStatement" + language)):
                errors.append(f"supportRetentionStatement{language} must explain the actual retention criteria")
    if hosting_mode == "provider-managed":
        if not valid_https(config.get("hostingPolicyUrl", "")):
            errors.append("hostingPolicyUrl must link to the hosting provider's public HTTPS privacy policy")
    elif placeholder(config.get("hostingRegion")):
        errors.append("hostingRegion is required and must not be a placeholder")
    checks = config.get("verified", {})
    required_checks = ["publisherIdentity", "supportChannel", "domainOwnership", "audience", "privacyTerms", "hosting"]
    if jurisdiction_mode == "specified":
        required_checks.append("jurisdiction")
    for field in required_checks:
        if checks.get(field) is not True:
            errors.append(f"verified.{field} must be true after owner verification")
    if config.get("childrenAudience") is True and checks.get("childrenSafeguards") is not True:
        errors.append("Children-directed release requires verified.childrenSafeguards")
    if config.get("reviewed") is not True:
        errors.append("reviewed must be true after publisher release-facts review; this does not certify legal approval")
    services = config.get("services", {})
    for name in SERVICE_NAMES:
        expected = (name == "firebase" and profile == "firebase-rankings") or (name == "rewardedAds" and profile == "offline-ads")
        if services.get(name) is not expected:
            errors.append(f"services.{name} must be {str(expected).lower()} for {profile}")
    if profile == "firebase-rankings":
        errors.extend(validate_firebase_config(config.get("firebase", {})))
    if profile == "offline-ads":
        # Teen (13+) non-personalised AdMob rewarded ads; app-ads.txt names the AdMob publisher.
        if config.get("childrenAudience") is not False or not isinstance(config.get("minimumAge"), int) or config.get("minimumAge") < 13:
            errors.append("offline-ads requires a 13+ audience that is not directed to children")
        if not ADMOB_PUBLISHER.fullmatch(str(config.get("adMobPublisherId", ""))):
            errors.append("adMobPublisherId must be the AdMob publisher ID (pub- followed by 16 digits) for app-ads.txt")
    stores = config.get("storeLinks", {})
    for name, allowed_host in (("appStore", "apps.apple.com"), ("googlePlay", "play.google.com")):
        value = stores.get(name, "")
        if value:
            try:
                parsed = urlsplit(value)
                safe = parsed.scheme == "https" and parsed.hostname == allowed_host and not parsed.username and not parsed.password and parsed.port in (None,443) and not parsed.fragment
                listing = (parsed.path == "/store/apps/details" and bool(re.fullmatch(r"id=[A-Za-z0-9_.]+", parsed.query))) if name == "googlePlay" else (bool(re.fullmatch(r"/(?:[a-z]{2}/)?app/(?:[^/]+/)?id[0-9]+", parsed.path)) and not parsed.query)
                if not safe or not listing or placeholder(value):
                    errors.append(f"storeLinks.{name} must be a real official store listing URL or empty")
            except ValueError:
                errors.append(f"storeLinks.{name} is not a valid store URL")
    return errors


def validate_firebase_config(settings):
    """Verify publisher decisions, not merely that an online boolean was flipped."""
    if not isinstance(settings, dict):
        return ["firebase must contain verified native/backend configuration"]
    errors = []
    patterns = {
        "projectId": r"[a-z][a-z0-9-]{4,28}[a-z0-9]",
        "region": r"[a-z]{2,16}-[a-z]{2,16}[0-9]",
        "functionName": r"[a-zA-Z][a-zA-Z0-9_-]{0,62}",
        "firestoreLocation": r"[a-z][a-z0-9-]{1,40}",
    }
    for field, pattern in patterns.items():
        value = settings.get(field, "")
        if not isinstance(value, str) or not re.fullmatch(pattern, value) or placeholder(value):
            errors.append(f"firebase.{field} must match the actual deployed project configuration")
    platforms = settings.get("nativePlatforms")
    if not isinstance(platforms, list) or not platforms or any(p not in ("ios", "android") for p in platforms) or len(set(platforms)) != len(platforms):
        errors.append("firebase.nativePlatforms must list each release platform once: ios and/or android")
        platforms = []
    for platform in platforms:
        id_field = "iosBundleId" if platform == "ios" else "androidPackageName"
        value = settings.get(id_field, "")
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", value) or placeholder(value):
            errors.append(f"firebase.{id_field} must be the registered release application identifier")
        if placeholder(settings.get(platform + "ConfigPath")):
            errors.append(f"firebase.{platform}ConfigPath must identify the real native registration file under Assets")
    days = settings.get("platformLogRetentionDays")
    if isinstance(days, bool) or not isinstance(days, int) or not 0 <= days <= 3650:
        errors.append("firebase.platformLogRetentionDays must be a confirmed integer from 0 to 3650")
    for field in ("platformLogDescription", "backupStatement", "inactiveAccountStatement", "deletionResponseStatement"):
        for language in ("En", "Ar"):
            if placeholder(settings.get(field + language)):
                errors.append(f"firebase.{field}{language} requires an approved operator disclosure")
    checks = settings.get("verified", {})
    for field in FIREBASE_CHECKS:
        if not isinstance(checks, dict) or checks.get(field) is not True:
            errors.append(f"firebase.verified.{field} must be true after actual operator verification")
    return errors


def load_content(profile="offline-default"):
    """Merge a reviewed variant without changing the frozen offline source."""
    if profile not in PROFILES:
        raise ValidationError("Unsupported public policy profile")
    content = read_json(SITE / "content/legal-content.json")
    validate_content(content)
    if profile == "offline-default":
        return content
    overlay = read_json(SITE / "content" / OVERLAYS[profile])
    if overlay.get("schemaVersion") != 1 or overlay.get("releaseProfile") != profile or set(overlay.get("locales", {})) != set(LANGUAGES):
        raise ValidationError("Policy overlay schema/profile/locales are invalid")
    content["releaseProfile"] = profile
    for language in LANGUAGES:
        locale = content["locales"][language]
        patch = overlay["locales"][language]
        if set(patch) - {"ui", "pages"} or set(patch.get("ui", {})) - set(locale["ui"]):
            raise ValidationError("Policy overlay has an unknown locale/UI key")
        locale["ui"].update(patch.get("ui", {}))
        for page_id, changes in patch.get("pages", {}).items():
            if page_id not in PAGE_IDS or set(changes) - {"title", "summary", "replaceSections", "appendSections"}:
                raise ValidationError("Policy overlay has an unknown page or operation")
            page = locale["pages"][page_id]
            for field in ("title", "summary"):
                if field in changes:
                    page[field] = changes[field]
            by_id = {s["id"]: i for i, s in enumerate(page["sections"])}
            replacements = changes.get("replaceSections", [])
            if len({s.get("id") for s in replacements}) != len(replacements):
                raise ValidationError("Policy overlay repeats a replacement section")
            for section in replacements:
                if section.get("id") not in by_id:
                    raise ValidationError("Policy overlay cannot replace an unknown section")
                page["sections"][by_id[section["id"]]] = copy.deepcopy(section)
            page["sections"].extend(copy.deepcopy(changes.get("appendSections", [])))
    validate_content(content)
    return content


def validate_content(content):
    errors = []
    if content.get("schemaVersion") != 1 or content.get("releaseProfile") not in PROFILES:
        errors.append("Content schema/profile does not match this renderer")
    locales = content.get("locales", {})
    if set(locales) != set(LANGUAGES):
        errors.append("Exactly English and Arabic content must be present")
    for language in LANGUAGES:
        locale = locales.get(language, {})
        pages = locale.get("pages", {})
        if set(pages) != set(PAGE_IDS):
            errors.append(f"{language}: all six page IDs must be present")
        for page_id, page in pages.items():
            ids = []
            if not page.get("title") or not page.get("summary"):
                errors.append(f"{language}/{page_id}: title and summary required")
            for section in page.get("sections", []):
                sid = section.get("id", "")
                ids.append(sid)
                if not re.fullmatch(r"[a-z][a-z0-9-]*", sid):
                    errors.append(f"{language}/{page_id}: unsafe section id {sid!r}")
                if not section.get("title") or not isinstance(section.get("paragraphs"), list) or not isinstance(section.get("items"), list):
                    errors.append(f"{language}/{page_id}/{sid}: malformed section")
            if len(ids) != len(set(ids)) or not ids:
                errors.append(f"{language}/{page_id}: section IDs must be nonempty and unique")
    if all(x in locales for x in LANGUAGES):
        if set(locales["en"].get("ui", {})) != set(locales["ar"].get("ui", {})):
            errors.append("UI translation keys differ")
        for page_id in PAGE_IDS:
            a = locales["en"].get("pages", {}).get(page_id, {})
            b = locales["ar"].get("pages", {}).get(page_id, {})
            shape = lambda page: [(s.get("id"), len(s.get("paragraphs", [])), len(s.get("items", []))) for s in page.get("sections", [])]
            if shape(a) != shape(b):
                errors.append(f"Translation section/content parity differs: {page_id}")
    raw = json.dumps(content, ensure_ascii=False)
    unknown = set(re.findall(r"\{\{(\w+)\}\}", raw)) - TOKENS
    if unknown:
        errors.append("Unknown template tokens: " + ", ".join(sorted(unknown)))
    if re.search(r"<\s*(?:script|iframe|img|a|p|br)\b", raw, re.I):
        errors.append("Document source must be plain text, not HTML")
    if errors:
        raise ValidationError("\n".join(errors))


def native_config_errors(settings):
    """Read app registrations locally; never print their contents or API keys."""
    errors = []
    platforms = settings.get("nativePlatforms", [])
    if not isinstance(platforms, list):
        return ["firebase.nativePlatforms must select the native registrations to verify"]
    for platform in platforms:
        if platform not in ("ios", "android"):
            continue
        relative = settings.get(platform + "ConfigPath", "")
        if not isinstance(relative, str) or not relative:
            errors.append(f"Missing Firebase {platform} native registration file")
            continue
        source = Path(relative)
        expected_name = "GoogleService-Info.plist" if platform == "ios" else "google-services.json"
        if source.is_absolute() or ".." in source.parts or not source.parts or source.parts[0] != "Assets" or source.name != expected_name:
            errors.append(f"Firebase {platform} registration path must be a project-relative {expected_name} under Assets")
            continue
        source = ROOT / source
        if not source.resolve().is_relative_to((ROOT / "Assets").resolve()) or any(p.is_symlink() for p in (source, *source.parents) if p == ROOT or ROOT in p.parents):
            errors.append(f"Firebase {platform} registration must be a regular project file, not a symlink")
            continue
        if not source.is_file():
            errors.append(f"Missing Firebase {platform} native registration file")
            continue
        try:
            if platform == "ios":
                with source.open("rb") as stream:
                    registration = plistlib.load(stream)
                app_id = registration.get("GOOGLE_APP_ID", "")
                valid = (registration.get("PROJECT_ID") == settings.get("projectId") and
                         registration.get("BUNDLE_ID") == settings.get("iosBundleId") and
                         isinstance(app_id, str) and bool(re.fullmatch(r"1:[0-9]+:ios:[0-9a-fA-F]+", app_id)) and
                         str(registration.get("GCM_SENDER_ID", "")) == app_id.split(":")[1])
            else:
                registration = read_json(source)
                info = registration.get("project_info", {})
                number = str(info.get("project_number", ""))
                clients = registration.get("client", [])
                valid = info.get("project_id") == settings.get("projectId") and number.isdecimal() and isinstance(clients, list)
                valid = valid and any(
                    isinstance(client, dict) and isinstance(client.get("client_info"), dict) and
                    client["client_info"].get("android_client_info", {}).get("package_name") == settings.get("androidPackageName") and
                    bool(re.fullmatch(r"1:" + re.escape(number) + r":android:[0-9a-fA-F]+", client["client_info"].get("mobilesdk_app_id", "")))
                    for client in clients)
            if not valid:
                errors.append(f"Firebase {platform} native registration does not match the declared project/application")
        except (OSError, ValueError, TypeError, AttributeError, IndexError, plistlib.InvalidFileException):
            errors.append(f"Firebase {platform} native registration is unreadable or malformed")
    return errors


def runtime_profile_errors(profile="offline-default", config=None):
    errors = []
    if profile not in PROFILES:
        return ["Unsupported runtime policy profile"]
    data = ROOT / "Assets/GemGarden/Resources/Data"
    leaderboard = data / "leaderboards.json"
    if leaderboard.exists():
        settings = read_json(leaderboard)
        if settings.get("enabled") or settings.get("gameCenterEnabled"):
            errors.append(f"Runtime leaderboards/Game Center enabled but public policy is {profile}")
    for path in data.glob("*.json"):
        if any(key in path.name.lower() for key in ("firebase", "backend")):
            settings = read_json(path)
            if settings.get("enabled") is True and not (profile == "firebase-rankings" and path.name == "firebase-backend.json"):
                errors.append(f"Runtime {path.name} enabled but public policy is {profile}")
    monetization_path = data / "monetization.json"
    # The standalone public-site repository has no game runtime; the game repository always does.
    monetization = read_json(monetization_path) if monetization_path.is_file() else None
    if monetization is None:
        pass
    elif monetization.get("purchasesEnabled"):
        errors.append(f"Runtime purchases enabled but no public policy profile covers them ({profile})")
    if monetization is not None and bool(monetization.get("rewardedAdsEnabled")) != (profile == "offline-ads"):
        errors.append(f"Runtime rewarded ads must be enabled exactly for the offline-ads profile (policy is {profile})")
    if monetization is not None and profile == "offline-ads" and (monetization.get("childDirected") is not False or monetization.get("personalizedAds") or monetization.get("trackingEnabled") or monetization.get("mediationEnabled")):
        errors.append("offline-ads runtime must be 13+, non-personalised, untracked and unmediated")
    if profile == "firebase-rankings":
        settings = (config or {}).get("firebase", {})
        if not isinstance(settings, dict):
            return errors + ["publisher.firebase must contain the matching runtime/native configuration"]
        runtime_path = data / "firebase-backend.json"
        runtime = read_json(runtime_path) if runtime_path.is_file() else {}
        if runtime.get("enabled") is not True:
            errors.append("Runtime Firebase must be explicitly enabled for a firebase-rankings release")
        for field in ("projectId", "region", "functionName"):
            if not settings.get(field) or runtime.get(field) != settings.get(field):
                errors.append(f"Runtime Firebase {field} must match publisher.firebase.{field}")
        errors.extend(native_config_errors(settings))
    return errors


def resolved_values(config, language):
    ar = language == "ar"
    verified = config.get("verified", {})
    pending = "بانتظار التحقق قبل النشر" if ar else "pending verification before publication"
    name = config.get("publisherName", "") if verified.get("publisherIdentity") and not placeholder(config.get("publisherName")) else ""
    email = config.get("supportEmail", "") if verified.get("supportChannel") and valid_email(config.get("supportEmail", "")) else ""
    base = config.get("baseUrl", "").rstrip("/") if verified.get("domainOwnership") and valid_https(config.get("baseUrl", "")) else ""
    retention = config.get("supportRetentionDays")
    support_retention = pending
    if verified.get("privacyTerms"):
        if config.get("supportRetentionMode", "fixed-days") == "purpose-limited":
            statement = config.get("supportRetentionStatementAr" if ar else "supportRetentionStatementEn", "")
            if not placeholder(statement):
                support_retention = statement
        elif isinstance(retention, int) and not isinstance(retention, bool):
            support_retention = (f"تُحذف رسائل الدعم خلال {retention} يوماً من إغلاق الطلب، ما لم يفرض القانون الاحتفاظ بمعلومات محددة لمدة أطول" if ar else f"Support messages are deleted within {retention} days after the request is closed, unless law requires specific information to be retained longer")
    hosting = pending
    if verified.get("hosting"):
        detail = config.get("hostingDescriptionAr" if ar else "hostingDescriptionEn", "")
        if detail:
            days=config.get("hostingLogRetentionDays")
            provider=config.get("hostingProvider","");region=config.get("hostingRegion","")
            if config.get("hostingRetentionMode", "fixed-days") == "provider-managed":
                hosting=(f"يستضيف هذا الموقع {provider}. {detail}" if ar else f"This website is hosted by {provider}. {detail}")
            else:
                logs=("لا يُحتفظ بسجلات الوصول المعتادة." if days==0 else f"يُحتفظ بسجلات الوصول المعتادة لمدة لا تتجاوز {days} يوماً.") if ar else ("Routine access logs are not retained." if days==0 else f"Routine access logs are retained for up to {days} days.")
                hosting=(f"يستضيف هذا الموقع {provider} في {region}. {logs} {detail}" if ar else f"This website is hosted by {provider} in {region}. {logs} {detail}")
    audience = config.get("audienceStatementAr" if ar else "audienceStatementEn", "") if verified.get("audience") else ""
    jurisdiction = config.get("jurisdiction") if verified.get("jurisdiction") and config.get("jurisdiction") else pending
    if config.get("jurisdictionMode", "specified") == "applicable-law":
        governing_law = ("تخضع هذه الشروط للقانون المنطبق، بما في ذلك أي حماية إلزامية للمستهلك والخصوصية في مكان إقامتك. ولا تختار هذه الشروط دولة بعينها أو محكمة حصرية، ولا تحد من حق لا يسمح القانون باستبعاده." if ar else "These terms are subject to applicable law, including mandatory consumer and privacy protections in your place of residence. They do not select a particular country's law or an exclusive court, and do not limit rights that cannot lawfully be excluded.")
    else:
        governing_law = (f"تخضع هذه الشروط لقوانين {jurisdiction}، باستثناء ما تفرضه القوانين الإلزامية في مكان إقامتك. ولا يحد هذا الاختيار من حقوق المستهلك الإلزامية أو اللجوء إلى المحكمة حيث يقتضي القانون." if ar else f"These terms are governed by the laws of {jurisdiction}, except where mandatory laws in your place of residence require otherwise. This choice does not remove mandatory consumer rights or access to a court where required by law.")
    firebase = config.get("firebase", {})
    firebase_checks = firebase.get("verified", {})
    def firebase_text(field, check):
        value = firebase.get(field + ("Ar" if ar else "En"), "")
        return value if firebase_checks.get(check) is True and not placeholder(value) else pending
    firebase_region = pending
    if firebase_checks.get("deployment") is True and firebase.get("region") and firebase.get("firestoreLocation"):
        firebase_region = (f"منطقة معالجة واجهة الخدمة: {firebase['region']}؛ موقع قاعدة البيانات: {firebase['firestoreLocation']}." if ar else f"Service processing region: {firebase['region']}; database location: {firebase['firestoreLocation']}.")
    firebase_logs = firebase_text("platformLogDescription", "platformLogs")
    days = firebase.get("platformLogRetentionDays")
    if firebase_checks.get("platformLogs") is True and isinstance(days, int) and not isinstance(days, bool):
        firebase_logs = (f"مدة الاحتفاظ المضبوطة لسجلات المنصة التي يديرها المشغّل: {days} يوماً. " if ar else f"Configured retention for operator-managed platform logs: {days} days. ") + firebase_logs
    return {
        "appVersion": config.get("appVersion", ""), "publisherName": name or pending,
        "effectiveDate": config.get("effectiveDate") or pending,
        "supportContact": email or ("عنوان الدعم لم يُعتمد بعد" if ar else "support address not yet verified"),
        "supportRetention": support_retention, "hostingStatement": hosting,
        "audienceStatement": audience or ("لم تُعتمد الفئة العمرية والجمهور المستهدف لهذا الإصدار بعد." if ar else "The age classification and intended audience for this release have not yet been approved."),
        "jurisdiction": jurisdiction, "governingLaw": governing_law,
        "firebaseRegion": firebase_region, "firebaseLogs": firebase_logs,
        "firebaseBackups": firebase_text("backupStatement", "backups"),
        "firebaseInactiveAccounts": firebase_text("inactiveAccountStatement", "inactiveAccounts"),
        "firebaseDeletionResponse": firebase_text("deletionResponseStatement", "externalDeletion"),
        "_name": name, "_email": email, "_base": base,
    }


def resolve_content(content, config):
    result = copy.deepcopy(content)
    def walk(value, replacements):
        if isinstance(value, str):
            return re.sub(r"\{\{(\w+)\}\}", lambda m: replacements[m.group(1)], value)
        if isinstance(value, list):
            return [walk(v, replacements) for v in value]
        if isinstance(value, dict):
            return {k: walk(v, replacements) for k, v in value.items()}
        return value
    for language in LANGUAGES:
        result["locales"][language] = walk(content["locales"][language], resolved_values(config, language))
    return result


def route(language, page_id):
    return f"{language}/" + ("" if page_id == "home" else page_id + "/")


def prefix(page_id):
    return "../" if page_id == "home" else "../../"


def esc(value):
    return html.escape(str(value), quote=True)


def head(title, summary, language, stylesheet, is_draft, canonical=""):
    # frame-ancestors is delivered by the host headers; browsers ignore it in meta.
    meta_csp = CSP.replace("; frame-ancestors 'none'", "")
    result = ["<!doctype html>", f'<html lang="{language}" dir="{"rtl" if language == "ar" else "ltr"}">', "<head>", '<meta charset="utf-8">', '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">', f'<meta http-equiv="Content-Security-Policy" content="{esc(meta_csp)}">', '<meta name="referrer" content="no-referrer">', '<meta name="color-scheme" content="light">', f'<meta name="robots" content="{"noindex, nofollow" if is_draft else "index, follow"}">', f"<title>{esc(title)} · Gem Garden</title>", f'<meta name="description" content="{esc(summary)}">', f'<link rel="stylesheet" href="{stylesheet}">']
    if canonical:
        result.append(f'<link rel="canonical" href="{esc(canonical)}">')
    result.append("</head>")
    return "\n".join(result)


def render_sections(page, language):
    parts = []
    for s in page["sections"]:
        paragraphs = "".join(f"<p>{esc(p)}</p>" for p in s["paragraphs"])
        items = "<ul>" + "".join(f"<li>{esc(i)}</li>" for i in s["items"]) + "</ul>" if s["items"] else ""
        parts.append(f'<section class="document-section" id="{s["id"]}"><h2>{esc(s["title"])}</h2>{paragraphs}{items}</section>')
    return "\n".join(parts)


def render_page(content, config, language, page_id, is_draft):
    locale = content["locales"][language]; ui = locale["ui"]; pages = locale["pages"]; page = pages[page_id]
    pre = prefix(page_id); values = resolved_values(config, language); other = "ar" if language == "en" else "en"
    canonical = values["_base"] + "/" + route(language, page_id) if values["_base"] and not is_draft else ""
    out = [head(page["title"], page["summary"], language, pre + "assets/site.css", is_draft, canonical), '<body id="top">', f'<a class="skip-link" href="#main">{esc(ui["skip"])}</a>']
    if is_draft:
        out.append(f'<aside class="draft-banner" aria-label="{esc(ui["draftShort"])}">{esc(ui["draft"])}</aside>')
    nav = "".join(f'<a href="{pre + route(language, p)}"' + (' aria-current="page"' if p == page_id else '') + f'>{esc(pages[p]["title"] if p != "home" else ui["brand"])}</a>' for p in PAGE_IDS)
    out.append(f'<header class="site-header"><div class="header-inner"><a class="brand" href="{pre + route(language, "home")}" aria-label="{esc(ui["brand"])}"><img src="{pre}assets/logo.webp" width="220" height="116" alt="{esc(ui["brand"])}"></a><nav aria-label="{esc(ui["navLabel"])}">{nav}</nav><a class="language-link" lang="{other}" hreflang="{other}" href="{pre + route(other, page_id)}">{esc(ui["languageLabel"])}</a></div></header>')
    if page_id == "home":
        out.append(f'<main id="main"><section class="hero"><div class="hero-copy"><p class="eyebrow">GEM GARDEN <span aria-hidden="true">✦</span> {esc(ui["offline"])}</p><h1>{esc(ui["tagline"])}</h1><p class="hero-summary">{esc(page["summary"])}</p><div class="hero-actions"><a class="button button-green" href="#game">{esc(ui["homeCta"])}</a><a class="button button-light" href="{pre + route(language, "support")}">{esc(ui["supportCta"])}</a></div><p class="release-note">{esc(ui["unavailable"])}</p></div><div class="hero-art"><img src="{pre}assets/garden.webp" width="800" height="1200" alt="" fetchpriority="high"><div class="art-caption"><img src="{pre}assets/gem-leaf.webp" width="48" height="48" alt=""><span>{esc(ui["worlds"])}</span></div></div></section><div class="feature-strip"><span><img src="{pre}assets/gem-star.webp" width="42" height="42" alt="">{esc(ui["levels"])}</span><span><img src="{pre}assets/gem-leaf.webp" width="42" height="42" alt="">{esc(ui["worlds"])}</span><span><img src="{pre}assets/heart.webp" width="42" height="42" alt="">{esc(ui["offline"])}</span></div><div class="home-content">{render_sections(page, language)}</div>')
        stores = config.get("storeLinks", {})
        if not is_draft and any(stores.values()):
            out.append('<div class="store-links">' + "".join(f'<a class="button button-green" rel="noreferrer noopener" href="{esc(url)}">{esc("App Store" if name == "appStore" else "Google Play")}</a>' for name,url in stores.items() if url) + '</div>')
        cards = "".join(f'<a class="info-card" href="{pre + route(language, p)}"><span class="card-number">0{i+1}</span><h2>{esc(pages[p]["title"])}</h2><p>{esc(pages[p]["summary"])}</p><span class="read-more">{esc(ui["readMore"])} <span aria-hidden="true">{"←" if language == "ar" else "→"}</span></span></a>' for i,p in enumerate(PAGE_IDS[1:]))
        out.append(f'<section class="information-grid" aria-label="{esc(ui["allPages"])}">{cards}</section></main>')
    else:
        toc = "".join(f'<li><a href="#{s["id"]}">{esc(s["title"])}</a></li>' for s in page["sections"])
        out.append(f'<main id="main"><div class="page-intro"><p class="eyebrow">GEM GARDEN · {esc(ui["allPages"])}</p><h1>{esc(page["title"])}</h1><p>{esc(page["summary"])}</p><div class="policy-meta"><span>{esc(ui["release"])} {esc(config["appVersion"])}</span><span>{esc(ui["updated"])}: {esc(values["effectiveDate"])}</span></div></div><div class="document-layout"><aside class="contents"><h2>{esc(ui["toc"])}</h2><ol>{toc}</ol><img class="contents-mascot" src="{pre}assets/mascot.webp" width="220" height="201" alt="" loading="lazy"></aside><article class="document">{render_sections(page, language)}')
        if page_id in ("support", "account-deletion", "privacy"):
            contact = f'<a class="button button-green" href="mailto:{quote(values["_email"], safe="@.+")}">{esc(ui["contact"])}</a>' if values["_email"] else f'<p class="pending-contact">{esc(ui["contactPending"])}</p>'
            out.append(f'<div class="contact-box">{contact}</div>')
        if page_id == "credits":
            licenses = sorted((SITE / "assets/licenses").glob("*.txt"))
            out.append(f'<section class="reference-links"><h2>{esc(ui["licenses"])}</h2><ul>' + "".join(f'<li><a href="{pre}assets/licenses/{quote(p.name)}">{esc(p.stem.replace("-", " "))}</a></li>' for p in licenses) + '</ul></section>')
        if page_id in ("privacy", "terms", "credits"):
            references=list(OFFICIAL_LINKS)
            hosting_policy=config.get("hostingPolicyUrl", "")
            if config.get("hostingRetentionMode") == "provider-managed" and valid_https(hosting_policy) and hosting_policy not in {item[2] for item in references}:
                references.append(("Hosting provider privacy policy", "سياسة خصوصية مزوّد الاستضافة", hosting_policy))
            out.append(f'<section class="reference-links"><h2>{esc(ui["references"])}</h2><ul>' + "".join(f'<li><a href="{esc(url)}" rel="noreferrer noopener">{esc(ar if language == "ar" else en)}</a></li>' for en,ar,url in references) + '</ul></section>')
        out.append(f'<a class="back-top" href="#top">{esc(ui["backTop"])}</a></article></div></main>')
    footer_links = "".join(f'<a href="{pre + route(language, p)}">{esc(pages[p]["title"])}</a>' for p in PAGE_IDS[1:])
    publisher = values["_name"] or ui["draftShort"]
    out.append(f'<footer class="site-footer"><div><strong>{esc(ui["brand"])}</strong><p>{esc(ui["footer"])}</p><small>{esc(publisher)}</small></div><nav aria-label="{esc(ui["allPages"])}">{footer_links}</nav></footer></body></html>')
    return "\n".join(out) + "\n"


def render_entry(content, is_draft, not_found=False, base_url=""):
    title = "Page not found · الصفحة غير موجودة" if not_found else "Gem Garden · حديقة الجواهر"
    # A host may serve 404.html at an arbitrary unknown URL. Root-relative links
    # remain functional there; preserve a configured deployment subdirectory.
    pre = urlsplit(base_url).path.rstrip("/") + "/" if not_found else ""
    text = "Choose a language to continue. اختر اللغة للمتابعة."
    out = [head(title,text,"en",pre+"assets/site.css",is_draft),'<body class="entry-body"><main class="entry-card" id="main">',f'<img src="{pre}assets/logo.webp" width="320" height="169" alt="Gem Garden · حديقة الجواهر">',f'<h1>{esc(title)}</h1>',f'<p>{esc(text)}</p>']
    if is_draft:
        out.append('<p class="entry-draft">DRAFT / مسودة — Not ready for public release / غير جاهز للنشر العام</p>')
    out.append(f'<div class="hero-actions"><a class="button button-green" href="{pre}en/" lang="en">English</a><a class="button button-green" href="{pre}ar/" lang="ar" dir="rtl">العربية</a></div></main></body></html>')
    return "\n".join(out) + "\n"


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__();self.ids=set();self.references=[];self.duplicates=[];self.forbidden=[]
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id"):
            if values["id"] in self.ids:self.duplicates.append(values["id"])
            self.ids.add(values["id"])
        for attr in ("href","src"):
            if attr in values:self.references.append((tag,attr,values[attr],values.get("rel","")))
        if tag in ("script","iframe","form","object","embed"):
            self.forbidden.append(tag)
        if any(k.lower().startswith("on") for k in values):self.forbidden.append("event-handler")


def audit_site(directory, base_path=""):
    directory = Path(directory).resolve();parsers={};errors=[];links=0
    for path in directory.rglob("*.html"):
        parser=PageParser();parser.feed(path.read_text(encoding="utf-8"));parsers[path]=parser
        if parser.duplicates:errors.append(f"{path.name}: duplicate ids {parser.duplicates}")
        if parser.forbidden:errors.append(f"{path.name}: forbidden active content {parser.forbidden}")
    for path,parser in parsers.items():
        for tag,attr,url,rel in parser.references:
            links += 1
            if not url or url == "#" or "{{" in url or "javascript:" in url.lower():
                errors.append(f"{path}: empty/placeholder/unsafe link {url!r}");continue
            parsed=urlsplit(url)
            if parsed.scheme or parsed.netloc:
                if attr == "src" or tag == "link" and rel != "canonical":
                    errors.append(f"{path}: external asset {url}")
                if parsed.scheme not in ("https","mailto"):errors.append(f"{path}: unsupported URL {url}")
                if re.search(r"(?:^|&)(?:utm_[^=]*|gclid|fbclid)=",parsed.query,re.I):errors.append(f"{path}: tracking URL {url}")
                continue
            local_path=unquote(parsed.path)
            if local_path.startswith("/"):
                if base_path and local_path.startswith(base_path.rstrip("/")+"/"):
                    local_path=local_path[len(base_path.rstrip("/")):]
                target=(directory/local_path.lstrip("/")).resolve()
            else:
                target=(path.parent/local_path).resolve() if local_path else path
            if not target.is_relative_to(directory):errors.append(f"{path}: link escapes site {url}");continue
            if target.is_dir():target=target/"index.html"
            if not target.exists():errors.append(f"{path}: broken link {url}")
            elif parsed.fragment and target in parsers and unquote(parsed.fragment) not in parsers[target].ids:
                errors.append(f"{path}: missing anchor {url}")
    for css in directory.rglob("*.css"):
        source=css.read_text(encoding="utf-8")
        if re.search(r"@import\b",source,re.I):errors.append(f"{css}: CSS imports are not allowed")
        for match in re.finditer(r"url\(\s*([^)]*?)\s*\)",source,re.I):
            value=match.group(1).strip("\"'")
            parsed=urlsplit(value)
            if parsed.scheme or parsed.netloc:errors.append(f"{css}: external CSS asset {value}");continue
            target=(css.parent/unquote(parsed.path)).resolve()
            if not target.is_relative_to(directory) or not target.is_file():errors.append(f"{css}: missing/unsafe CSS asset {value}")
    if errors:raise ValidationError("\n".join(errors))
    return {"htmlPages":len(parsers),"checkedReferences":links,"errors":[]}


def prepare_assets():
    from PIL import Image
    assets=SITE/"assets";assets.mkdir(parents=True,exist_ok=True);records=[]
    jobs=(("Worlds/world_0.png","garden.webp",(800,1200),85),("logo_painted.png","logo.webp",(640,340),90),("mascot.png","mascot.webp",(440,402),87),("gem_0.png","gem-star.webp",(96,96),90),("gem_2.png","gem-leaf.webp",(96,96),90),("heart.png","heart.webp",(96,96),90))
    for source,name,size,quality in jobs:
        src=ROOT/"Assets/GemGarden/Resources/Art"/source;im=Image.open(src);im.thumbnail(size,Image.Resampling.LANCZOS);target=assets/name
        im.save(target,"WEBP",quality=quality,method=6)
        records.append({"source":str(src.relative_to(ROOT)),"output":name,"dimensions":list(im.size),"sha256":hashlib.sha256(target.read_bytes()).hexdigest()})
    fonts=ROOT/"Assets/GemGarden/Resources/Fonts";licenses=assets/"licenses";licenses.mkdir(exist_ok=True)
    for name in ("LilitaOne-Regular.ttf","NotoSansArabic-Bold.ttf"):
        shutil.copyfile(fonts/name,assets/name)
    for name in ("LilitaOne-LICENSE.txt","NotoSansArabic-LICENSE.txt"):
        shutil.copyfile(fonts/name,licenses/name)
    package_prefixes=("com.unity.nuget.newtonsoft-json@","com.unity.services.authentication@","com.unity.services.leaderboards@","com.unity.services.friends@","com.unity.services.core@","com.unity.services.wire@","com.unity.ugui@","com.unity.2d.sprite@")
    for package_prefix in package_prefixes:
        matches=sorted((ROOT/"Library/PackageCache").glob(package_prefix+"*"))
        if not matches:continue
        for name in ("LICENSE.md","Third Party Notices.md"):
            src=matches[0]/name
            if src.exists():
                safe_name=package_prefix.split("@")[0]+"-"+name.replace(" ","-").replace(".md",".txt")
                shutil.copyfile(src,licenses/safe_name)
    write_json(assets/"provenance.json",{"schemaVersion":1,"purpose":"Lightweight website copies; game source assets unchanged","images":records,"fonts":"Unmodified local TTFs; original OFL notices in licenses/"})


def build_site(config_path=SITE/"publisher.json", output_dir=SITE/"dist", generated_dir=SITE/"generated", release=False, sync_unity=False):
    config=read_json(config_path);content=load_content(config.get("releaseProfile"))
    blockers=validate_config(config)+runtime_profile_errors(config.get("releaseProfile"),config)
    if release and blockers:
        raise ValidationError("Release blocked:\n- "+"\n- ".join(blockers))
    is_draft=not release;resolved=resolve_content(content,config)
    output=Path(output_dir);generated=Path(generated_dir)
    if output.resolve() in (ROOT.resolve(),SITE.resolve(),Path.home().resolve(),Path("/").resolve()):
        raise ValidationError("Output must be a dedicated site build directory")
    output.mkdir(parents=True,exist_ok=True);generated.mkdir(parents=True,exist_ok=True)
    if not (SITE/"assets/logo.webp").exists():raise ValidationError("Website assets missing; run with --prepare-assets in Tools/.venv first")
    shutil.copytree(SITE/"assets",output/"assets",dirs_exist_ok=True)
    shutil.copyfile(SITE/"site.css",output/"assets/site.css")
    for language in LANGUAGES:
        for page_id in PAGE_IDS:
            target=output/route(language,page_id)/"index.html";target.parent.mkdir(parents=True,exist_ok=True)
            target.write_text(render_page(resolved,config,language,page_id,is_draft),encoding="utf-8")
    values=resolved_values(config,"en")
    (output/"index.html").write_text(render_entry(resolved,is_draft),encoding="utf-8")
    (output/"404.html").write_text(render_entry(resolved,is_draft,True,values["_base"]),encoding="utf-8")
    (output/".nojekyll").write_text("",encoding="utf-8")
    documents=[{"id":page_id,"language":language,**resolved["locales"][language]["pages"][page_id]} for language in LANGUAGES for page_id in PAGE_IDS]
    artifact={"schemaVersion":1,"releaseProfile":config["releaseProfile"],"isDraft":is_draft,"publisherName":values["_name"],"supportEmail":values["_email"],"baseUrl":values["_base"],"documents":documents}
    write_json(generated/"legal-documents.json",artifact)
    write_json(output/"legal-documents.json",artifact)
    links={"schemaVersion":1,"isDraft":is_draft,"baseUrl":values["_base"],"links":[{"id":p,"language":lang,"url":values["_base"]+"/"+route(lang,p) if values["_base"] and not is_draft else ""} for lang in LANGUAGES for p in PAGE_IDS]}
    write_json(generated/"public-links.json",links)
    header_lines=["/*",f"  Content-Security-Policy: {CSP}","  Referrer-Policy: no-referrer","  X-Content-Type-Options: nosniff","  X-Frame-Options: DENY","  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()"]
    if is_draft:header_lines.append("  X-Robots-Tag: noindex, nofollow")
    (output/"_headers").write_text("\n".join(header_lines)+"\n",encoding="utf-8")
    robots="User-agent: *\nDisallow: /\n" if is_draft else "User-agent: *\nAllow: /\nSitemap: "+values["_base"]+"/sitemap.xml\n"
    (output/"robots.txt").write_text(robots,encoding="utf-8")
    if config.get("releaseProfile")=="offline-ads" and ADMOB_PUBLISHER.fullmatch(str(config.get("adMobPublisherId",""))):
        # Google's authorized-sellers line for AdMob, served from the developer website root.
        (output/"app-ads.txt").write_text(f"google.com, {config['adMobPublisherId']}, DIRECT, f08c47fec0942fa0\n",encoding="utf-8")
    elif (output/"app-ads.txt").exists():
        (output/"app-ads.txt").unlink()
    if not is_draft:
        sitemap=ET.Element("urlset",xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for loc in [values["_base"]+"/"]+[v["url"] for v in links["links"]]:ET.SubElement(ET.SubElement(sitemap,"url"),"loc").text=loc
        ET.ElementTree(sitemap).write(output/"sitemap.xml",encoding="utf-8",xml_declaration=True)
    elif (output/"sitemap.xml").exists():
        (output/"sitemap.xml").unlink()
    audit=audit_site(output,urlsplit(values["_base"]).path)
    report={"schemaVersion":1,"mode":"release" if release else "preview","isDraft":is_draft,"releaseBlockers":blockers,"offlineDocuments":len(documents),"audit":audit,"deployed":False}
    write_json(generated/"build-report.json",report)
    if sync_unity:
        target=ROOT/"Assets/GemGarden/Resources/Data/legal-documents.json"
        shutil.copyfile(generated/"legal-documents.json",target)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",type=Path,default=SITE/"publisher.json")
    parser.add_argument("--output",type=Path,default=SITE/"dist")
    parser.add_argument("--generated-dir",type=Path,default=SITE/"generated")
    parser.add_argument("--release",action="store_true",help="Require verified publisher, audience, hosting and policy details; remove DRAFT only after passing")
    parser.add_argument("--prepare-assets",action="store_true",help="Refresh optimized website copies from the original game assets")
    parser.add_argument("--sync-unity",action="store_true",help="Explicitly copy the generated offline JSON into Resources/Data; does not touch its metadata")
    args=parser.parse_args()
    try:
        if args.prepare_assets:prepare_assets()
        report=build_site(args.config,args.output,args.generated_dir,args.release,args.sync_unity)
    except (ValidationError,OSError,ValueError) as error:
        print(str(error),file=sys.stderr);return 2
    print(json.dumps(report,ensure_ascii=False,indent=2));return 0


if __name__ == "__main__":
    raise SystemExit(main())
