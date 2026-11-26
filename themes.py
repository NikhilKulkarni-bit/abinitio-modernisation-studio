"""Visual themes. Viewers switch theme from the top bar; STUDIO_THEME sets the default."""
import os

THEMES = {
    'capgemini': dict(
        dark=False, on_accent='#FFFFFF', label='Capgemini Blue', base='light',
        bg='#F4F7FA', surface='#FFFFFF', soft='#EAF1F7', ink='#0B1F33', muted='#5A6B7E', faint='#8A99AA', line='#D9E2EC',
        accent='#0070AD', accent2='#12ABDB', bar='#0B1F33', bar_ink='#FFFFFF', bar_muted='#8FB3D1', bar_line='rgba(255,255,255,.3)',
        sub_on='#0B1F33', sub_on_ink='#FFFFFF', good='#2E8540', warn='#B86E00', bad='#C8102E', hfont='inherit', hweight=500),
    'midnight': dict(
        dark=True, on_accent='#04121F', label='Midnight', base='dark',
        bg='#08121D', surface='#0F1C2B', soft='#142538', ink='#E8EEF5', muted='#97A8BC', faint='#6E8197', line='#223650',
        accent='#12ABDB', accent2='#3DE0C8', bar='#040B13', bar_ink='#FFFFFF', bar_muted='#6FA9CF', bar_line='rgba(255,255,255,.2)',
        sub_on='#12ABDB', sub_on_ink='#04121F', good='#3DCB7A', warn='#F2A93B', bad='#FF5D6C', hfont='inherit', hweight=500),
    'private': dict(
        dark=False, on_accent='#FFFFFF', label='Private Banking', base='light',
        bg='#F6F3EE', surface='#FFFFFF', soft='#EFE9DF', ink='#1E2A2C', muted='#6A645C', faint='#9A9187', line='#E3DACB',
        accent='#0F5257', accent2='#B08D57', bar='#0F3436', bar_ink='#F6F3EE', bar_muted='#CDB68E', bar_line='rgba(246,243,238,.3)',
        sub_on='#0F5257', sub_on_ink='#FFFFFF', good='#2F7A4B', warn='#A8670A', bad='#A61B29',
        hfont="Georgia, 'Liberation Serif', 'Times New Roman', serif", hweight=700),
    'graphite': dict(
        dark=False, on_accent='#FFFFFF', label='Graphite & Emerald', base='light',
        bg='#FFFFFF', surface='#F7F8FA', soft='#EEF1F4', ink='#101828', muted='#5D6B82', faint='#98A2B3', line='#E4E7EC',
        accent='#047857', accent2='#10B981', bar='#FFFFFF', bar_ink='#101828', bar_muted='#047857', bar_line='#D0D5DD',
        sub_on='#101828', sub_on_ink='#FFFFFF', good='#047857', warn='#B54708', bad='#D92D20', hfont='inherit', hweight=700),
}
DEFAULT = 'capgemini'


def current():
    name = os.environ.get('STUDIO_THEME', DEFAULT).strip().lower()
    return name if name in THEMES else DEFAULT



CSS = """
<style>
:root{--bg:%(bg)s;--surface:%(surface)s;--soft:%(soft)s;--ink:%(ink)s;--muted:%(muted)s;--faint:%(faint)s;--line:%(line)s;
--accent:%(accent)s;--accent2:%(accent2)s;--bar:%(bar)s;--bar-ink:%(bar_ink)s;--bar-muted:%(bar_muted)s;--bar-line:%(bar_line)s;
--sub-on:%(sub_on)s;--on-accent:%(on_accent)s;--sub-on-ink:%(sub_on_ink)s;--good:%(good)s;--warn:%(warn)s;--bad:%(bad)s;--hfont:%(hfont)s;--hweight:%(hweight)s;--radius:10px}
.stApp,[data-testid="stAppViewContainer"],[data-testid="stMain"],[data-testid="stBottom"]>div,[data-testid="stBottomBlockContainer"]{background:var(--bg);color:var(--ink)}
.stApp p,.stApp li,.stApp label,.stApp h1,.stApp h2,.stApp h3,.stApp h4,.stApp h5,.stApp td,.stApp th,.stApp summary,[data-testid="stPopoverBody"] p,[data-testid="stPopoverBody"] label{color:var(--ink)}
[data-testid="stCaptionContainer"],.stApp [data-testid="stCaptionContainer"] p{color:var(--muted)}
.stApp a{color:var(--accent)}
[data-testid="stHeaderActionElements"]{display:none !important}
.stApp [data-baseweb="input"],.stApp [data-baseweb="base-input"],.stApp [data-baseweb="select"]>div,.stApp [data-baseweb="textarea"],.stApp input,.stApp textarea,
[data-testid="stPopoverBody"] [data-baseweb="input"],[data-testid="stPopoverBody"] input{background-color:var(--soft) !important;color:var(--ink) !important;border-color:var(--line) !important}
.stApp [data-baseweb="input"]:focus-within,.stApp [data-baseweb="select"]>div:focus-within,.stApp [data-baseweb="textarea"]:focus-within{border-color:var(--accent) !important}
.stApp [data-baseweb="select"] svg{color:var(--muted)}
[data-baseweb="popover"]>div,[data-baseweb="popover"] ul,[data-baseweb="menu"],[role="listbox"],[data-testid="stPopoverBody"]{background-color:var(--surface) !important;color:var(--ink)}
[role="option"],[role="option"] *{color:var(--ink) !important}
[role="option"]:hover,[role="option"][aria-selected="true"]{background-color:var(--soft) !important}
.stApp button[kind="secondary"],[data-testid="stPopoverBody"] button[kind="secondary"],.stApp a[data-testid="stBaseLinkButton-secondary"]{background-color:var(--surface);color:var(--ink);border-color:var(--line)}
.stApp button[kind="secondary"] p,[data-testid="stPopoverBody"] button[kind="secondary"] p{color:var(--ink)}
.stApp button[kind="secondary"]:hover{border-color:var(--accent);color:var(--accent)}
.stApp button[kind="secondary"]:hover p{color:var(--accent)}
.stApp button[kind="primary"]{background-color:var(--accent);border-color:var(--accent);color:var(--on-accent)}
.stApp button[kind="primary"] p{color:var(--on-accent)}
.stApp button[kind="primary"]:hover{filter:brightness(1.08)}
.stApp button:disabled,.stApp button:disabled p{opacity:.6}
[data-testid="stRadioOption"]:has(input:checked)>div:first-child,[data-testid="stRadioOption"]:has(input:checked)>div:first-child>div{background-color:var(--accent) !important;border-color:var(--accent) !important}
[data-testid="stRadioOption"]:has(input:checked)>div:first-child>div{background-color:var(--surface) !important}
[data-testid="stRadioOption"]:not(:has(input:checked))>div:first-child{background-color:var(--surface) !important;border-color:var(--faint) !important}
.stApp [data-baseweb="tag"],[data-testid="stMultiSelectTagsContainer"] span[role="group"]>span{background-color:var(--accent) !important;color:var(--on-accent) !important}
.stApp [data-baseweb="tag"] *{color:var(--on-accent) !important}
[data-testid="stTab"] p{color:var(--muted)}
[data-testid="stTab"][aria-selected="true"] p{color:var(--accent)}
[data-baseweb="tab-highlight"]{background-color:var(--accent) !important}
[data-baseweb="tab-border"]{background-color:var(--line) !important}
[data-testid="stExpander"] details{border-color:var(--line) !important}
[data-testid="stExpander"] summary{background-color:var(--surface) !important}
[data-testid="stExpander"] summary:hover{background-color:var(--soft) !important}
html,body{background-color:var(--bg) !important}
[data-testid="stExpander"] summary svg{color:var(--muted)}
[data-testid="stSlider"] [role="slider"]{background-color:var(--accent) !important;box-shadow:none}
[data-testid="stSliderThumbValue"],[data-testid="stSliderThumbValue"] *{color:var(--accent) !important}
[data-testid="stNumberInputContainer"] button{background-color:var(--soft) !important;color:var(--ink) !important}
[data-testid="stFileUploaderDropzoneInstructions"] span,[data-testid="stFileUploaderDropzoneInstructions"] small{color:var(--muted)}
[data-testid="stFileUploaderFileName"]{color:var(--ink)}
[data-testid="stChatInput"],[data-testid="stChatInput"]>div{background-color:var(--soft) !important;border-color:var(--line) !important}
[data-testid="stChatInput"] textarea{color:var(--ink) !important;-webkit-text-fill-color:var(--ink) !important}
[data-testid="stChatInput"] textarea::placeholder{color:var(--muted) !important;-webkit-text-fill-color:var(--muted) !important;opacity:1}
[data-testid="stChatInput"] button{color:var(--accent) !important}
[data-testid="stCheckbox"] p,[data-testid="stToggle"] p{color:var(--ink)}
.stApp code{background:var(--soft);color:var(--ink)}
header[data-testid="stHeader"],[data-testid="stToolbar"],[data-testid="stDecoration"],footer,#MainMenu,
section[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="stExpandSidebarButton"]{display:none !important}
.block-container{padding-top:0 !important;padding-bottom:2rem;max-width:1440px}
body,p,li,td,th,label,input,textarea,button{font-variant-numeric:tabular-nums}
h1,h2,h3{letter-spacing:-.01em;font-family:var(--hfont)}
.st-key-topbar{background:var(--bar);margin:0;padding:14px 24px 12px 24px;border:1px solid var(--bar-line);border-top:none;border-bottom:3px solid var(--accent2);border-radius:0 0 12px 12px}
.st-key-topbar p,.st-key-topbar span,.st-key-topbar div{color:var(--bar-ink)}
.brand{display:flex;align-items:center;gap:14px;white-space:nowrap}
.brand .mark{font-weight:700;font-size:21px;letter-spacing:.01em;color:var(--bar-ink)}
.brand .mark b{color:var(--accent2);font-weight:700}
.brand .sep{width:1px;height:26px;background:var(--bar-line)}
.brand .prod{font-weight:400;font-size:16px;color:var(--bar-ink);font-family:var(--hfont)}
.brand .prod small{display:block;font-size:11.5px;color:var(--bar-muted);letter-spacing:.06em;text-transform:uppercase;font-family:Ubuntu,sans-serif}
.chip{display:inline-block;border:1px solid var(--bar-line);border-radius:999px;padding:5px 12px;font-size:12.5px;color:var(--bar-ink);opacity:.9;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%%}
.chip b{font-weight:500}
.st-key-topbar button,.st-key-topbar a{background:transparent !important;border:1px solid var(--bar-line) !important}
.st-key-topbar button p,.st-key-topbar a p{color:var(--bar-ink) !important}
.st-key-journey{background:var(--surface);margin:12px 0 0 0;padding:4px 16px 2px 16px;border:1px solid var(--line);border-radius:12px}
.st-key-journey [data-testid="stHorizontalBlock"]{gap:0 !important}
.st-key-journey button{width:100%%;border:none !important;border-radius:0 !important;background:transparent !important;box-shadow:none !important;
  border-bottom:3px solid transparent !important;padding:10px 6px 4px 6px !important;justify-content:center !important;min-height:0 !important}
.st-key-journey button p{font-size:14.5px;color:var(--muted) !important;font-weight:500;text-align:center;white-space:nowrap}
.st-key-journey button div{justify-content:center !important;width:100%%}
.st-key-journey button:hover p{color:var(--accent) !important}
.st-key-journey button[kind="primary"]{border-bottom:3px solid var(--accent) !important}
.st-key-journey button[kind="primary"] p{color:var(--ink) !important}
.st-key-journey .jdesc{display:block;font-size:11.5px;line-height:16px;height:16px;color:var(--faint);margin:-12px 0 10px 0;padding:0 4px;text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.st-key-journey [data-testid="stMarkdownContainer"] p:has(.jdesc){margin:0}
[class*="st-key-prof_"]{background:var(--surface);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:10px;padding:12px 16px;margin:4px 0 10px 0}
[class*="st-key-prof_"] p{color:var(--ink) !important;font-size:15px;line-height:1.55;margin:0}
.defcat{color:var(--accent);font-size:12px;text-transform:uppercase;letter-spacing:.06em}
.st-key-subnav{margin-top:14px}
.st-key-subnav button{border-radius:999px !important;padding:4px 16px !important;min-height:0 !important;background:var(--surface) !important;border:1px solid var(--line) !important}
.st-key-subnav button p{font-size:13.5px;color:var(--muted) !important}
.st-key-subnav button[kind="primary"]{background:var(--sub-on) !important;border-color:var(--sub-on) !important}
.st-key-subnav button[kind="primary"] p{color:var(--sub-on-ink) !important}
.hero{padding:26px 0 18px 0;margin-bottom:10px;border-bottom:1px solid var(--line)}
.hero .eyebrow{font-size:12px;font-weight:500;letter-spacing:.12em;text-transform:uppercase;color:var(--accent);margin-bottom:6px}
.hero h1{font-family:var(--hfont);font-size:32px;font-weight:var(--hweight);color:var(--ink);margin:0 0 6px 0;padding:0;line-height:1.15}
.hero p{color:var(--muted);margin:0;font-size:15.5px;max-width:980px}
.hero.big{padding:40px 0 26px 0}
.hero.big h1{font-size:40px}
.hero.big p{font-size:17px}
.card{background:var(--surface);border:1px solid var(--line);border-top:3px solid var(--accent);border-radius:var(--radius);padding:14px 16px 12px 16px;height:100%%}
.card .v{font-family:var(--hfont);font-size:30px;font-weight:var(--hweight);color:var(--ink);line-height:1.1}
.card .l{font-size:13px;color:var(--muted);margin-top:4px;font-weight:500}
.card .s{font-size:12px;color:var(--faint);margin-top:3px}
.card.warn{border-top-color:var(--warn)}.card.warn .v{color:var(--warn)}
.card.bad{border-top-color:var(--bad)}.card.bad .v{color:var(--bad)}
.card.good{border-top-color:var(--good)}.card.good .v{color:var(--good)}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:var(--radius);padding:18px 20px;height:100%%}
.tile .k{font-size:12px;font-weight:500;letter-spacing:.1em;text-transform:uppercase;color:var(--accent2)}
.tile .t{font-family:var(--hfont);font-size:17px;font-weight:var(--hweight);color:var(--ink);margin:6px 0 4px 0}
.tile .d{font-size:13.5px;color:var(--muted);line-height:1.45}
.step{display:none}
.pill{display:inline-block;padding:2px 10px;border-radius:999px;font-size:12px;font-weight:500}
.p-converted,.p-MATCH,.p-PASS{background:color-mix(in srgb,var(--good) 16%%,transparent);color:var(--good)}
.p-partial,.p-TEXT{background:color-mix(in srgb,var(--warn) 16%%,transparent);color:var(--warn)}
.p-unconverted,.p-DIFFERENCES,.p-FAIL,.p-MISSING{background:color-mix(in srgb,var(--bad) 16%%,transparent);color:var(--bad)}
.sec{font-size:12.5px;font-weight:500;letter-spacing:.1em;color:var(--ink);text-transform:uppercase;margin:14px 0 6px 0;padding-left:10px;border-left:3px solid var(--accent2)}
[data-testid="stExpander"] details{background:var(--surface);border-radius:var(--radius)}
[data-testid="stTabs"] [data-baseweb="tab"] p{font-size:14.5px;font-weight:500}
[data-testid="stDataFrame"]{border-radius:8px}
[data-testid="stFileUploaderDropzone"]{background:var(--soft);border:1px dashed var(--line)}
.stButton button[kind="primary"],.stDownloadButton button{font-weight:500}
.foot{margin-top:40px;padding:16px 0;border-top:1px solid var(--line);color:var(--faint);font-size:12px;display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px}
@media (max-width:900px){.st-key-topbar,.st-key-journey{padding-left:12px;padding-right:12px}.brand .prod small{display:none}.hero h1{font-size:26px}}
</style>"""


DARK = '''<style>
[data-testid="stDataFrame"],[data-testid="stTable"],[data-testid="stCode"],[data-testid="stGraphVizChart"] svg{filter:invert(.9) hue-rotate(180deg)}
[data-testid="stAlert"]>div{background-color:var(--soft) !important}
</style>'''


def css(name):
    t = THEMES[name]
    return CSS % t + (DARK if t['dark'] else '')
