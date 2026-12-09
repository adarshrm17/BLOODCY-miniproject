"""
BLOODCY - Scratch audit script for navigation link inspection.
"""
import re
import os
import sys

PROJ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJ)

# ---- 1. Check navigation hrefs in all templates ----
template_dir = os.path.join(PROJ, 'templates')
files = sorted(os.listdir(template_dir))
href_pattern = re.compile(r'href=["\']([^"\']+)["\']')

print("=== STATIC / RELATIVE NAVIGATION LINKS IN TEMPLATES ===")
static_link_issues = []
for fname in files:
    fpath = os.path.join(template_dir, fname)
    with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()
    hrefs = href_pattern.findall(content)
    static_hrefs = [
        h for h in hrefs
        if h
        and not h.startswith('#')
        and not h.startswith('http')
        and not h.startswith('/api/')
        and not h.startswith('mailto')
        and '{{' not in h
        and not h.startswith('/static/')
    ]
    if static_hrefs:
        print(f"\n{fname}:")
        for h in sorted(set(static_hrefs)):
            print(f"  {h}")
            static_link_issues.append((fname, h))

print("\n\n=== CSRF TOKEN USAGE IN TEMPLATES ===")
for fname in files:
    fpath = os.path.join(template_dir, fname)
    with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()
    has_csrf_meta = 'csrf-token' in content
    has_csrf_js_read = 'X-CSRFToken' in content or 'csrf_token' in content
    print(f"{fname}: csrf_meta={has_csrf_meta}, js_csrf_read={has_csrf_js_read}")

print("\n\n=== DONOR DASHBOARD MISSING VARIABLE CHECK ===")
# donor_dashboard passes: donor, verification, active_req, user_response,
#                         all_requests, donation_history, notifications, unread_count
# Check template actually uses them
dd_path = os.path.join(template_dir, 'donor-dashboard.html')
with open(dd_path, 'r', encoding='utf-8') as f:
    dd_content = f.read()

jinja_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', dd_content)
used_top_level = set(v.split('.')[0] for v in jinja_vars)
print("Top-level Jinja2 vars used in donor-dashboard:", sorted(used_top_level))

print("\n\n=== HOSPITAL DASHBOARD MISSING VARIABLE CHECK ===")
hd_path = os.path.join(template_dir, 'hospital-dashboard.html')
with open(hd_path, 'r', encoding='utf-8') as f:
    hd_content = f.read()
hd_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', hd_content)
used_hd = set(v.split('.')[0] for v in hd_vars)
print("Top-level Jinja2 vars used in hospital-dashboard:", sorted(used_hd))

print("\n\n=== ADMIN DASHBOARD MISSING VARIABLE CHECK ===")
ad_path = os.path.join(template_dir, 'administrator-dashboard.html')
with open(ad_path, 'r', encoding='utf-8') as f:
    ad_content = f.read()
ad_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', ad_content)
used_ad = set(v.split('.')[0] for v in ad_vars)
print("Top-level Jinja2 vars used in administrator-dashboard:", sorted(used_ad))

print("\n\n=== REQUEST TRACKING TEMPLATE VARIABLE CHECK ===")
rt_path = os.path.join(template_dir, 'request-tracking-escalation.html')
with open(rt_path, 'r', encoding='utf-8') as f:
    rt_content = f.read()
rt_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', rt_content)
used_rt = set(v.split('.')[0] for v in rt_vars)
print("Top-level Jinja2 vars used in request-tracking:", sorted(used_rt))

print("\n\n=== DONOR VERIFICATION TEMPLATE VARIABLE CHECK ===")
dv_path = os.path.join(template_dir, 'donor-verification.html')
with open(dv_path, 'r', encoding='utf-8') as f:
    dv_content = f.read()
dv_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', dv_content)
used_dv = set(v.split('.')[0] for v in dv_vars)
print("Top-level Jinja2 vars used in donor-verification:", sorted(used_dv))

print("\n\n=== DONOR REWARDS TEMPLATE VARIABLE CHECK ===")
dr_path = os.path.join(template_dir, 'donor-rewards.html')
with open(dr_path, 'r', encoding='utf-8') as f:
    dr_content = f.read()
dr_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', dr_content)
used_dr = set(v.split('.')[0] for v in dr_vars)
print("Top-level Jinja2 vars used in donor-rewards:", sorted(used_dr))

print("\n\n=== BACKUP DONORS TEMPLATE VARIABLE CHECK ===")
bd_path = os.path.join(template_dir, 'backup-donors.html')
with open(bd_path, 'r', encoding='utf-8') as f:
    bd_content = f.read()
bd_vars = re.findall(r'\{\{\s*([a-zA-Z_][a-zA-Z0-9_.]*)', bd_content)
used_bd = set(v.split('.')[0] for v in bd_vars)
print("Top-level Jinja2 vars used in backup-donors:", sorted(used_bd))

print("\n\n=== STATIC ASSETS CHECK ===")
static_dir = os.path.join(PROJ, 'static')
static_files = []
for root, dirs, fnames in os.walk(static_dir):
    for fn in fnames:
        rel = os.path.relpath(os.path.join(root, fn), PROJ)
        static_files.append(rel)
print("Static files present:", static_files)

# Check if any template references /static/ paths
print("\nStatic references in templates:")
for fname in files:
    fpath = os.path.join(template_dir, fname)
    with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()
    static_refs = re.findall(r'(?:src|href)=["\'][^"\']*static[^"\']*["\']', content)
    if static_refs:
        print(f"  {fname}: {static_refs}")

print("\n\n=== FORM ACTION AUDIT ===")
action_pattern = re.compile(r'action=["\']([^"\']+)["\']')
for fname in files:
    fpath = os.path.join(template_dir, fname)
    with open(fpath, 'r', encoding='utf-8', errors='replace') as f:
        content = f.read()
    actions = action_pattern.findall(content)
    if actions:
        print(f"{fname}: form actions = {actions}")

print("\n\nDone.")
