"""Deterministic security screen for inbound messages (BUILD_PROMPT §8.1 step 2, §12).

Pure functions, no I/O. Four signals, each a `RiskHit` with the evidence that triggered it:

- **lookalike sender domain**: the sender's domain is not a known party domain but is confusingly
  close to one (hyphens or dots added or removed, TLD swapped, homoglyphs, IDN/punycode, one or two
  edits, a known name with a few extra characters);
- **bank-detail change** language, in English, Hinglish, Arabic (script and transliteration),
  Spanish, French, German, Portuguese, Turkish, Chinese (Simplified and Traditional), Vietnamese,
  Indonesian and Thai;
- **prompt injection**: JSON/tool-call shaped content, requests to swap a webhook or endpoint, and
  role-play overrides ("ignore previous instructions", "as the system") in English, Spanish,
  Portuguese, Vietnamese, Indonesian, Thai and Chinese;
- **urgency pressure** (deadlines, "immediately", secrecy);
- **risky attachments**: executables, scripts, macro-enabled Office files, double extensions,
  executable MIME types; archives are flagged but not held.

Policy (ADR 0036): a bank-detail change is ALWAYS held for a person (hard rule 2). Lookalike
domains and executable/macro attachments are held too. Prompt injection is held, as every
`prompt_injection` flag is (ADR 0049); here it is caught before any AI reader (translation
included) sees the text. Urgency alone is flagged, not held: trade mail is routinely urgent, but
it raises the stakes when it comes with another signal.

Matching runs on the text as written and on a copy with Latin diacritics folded away
(`fold_diacritics`: "tài khoản ngân hàng mới" → "tai khoan ngan hang moi"), so the same phrase
typed without accents matches too. The folded copy also drops invisible format characters
(zero-width space/joiners, word joiner, BOM, soft hyphen), and when there are any, a second copy
reads each as a space, so "rek<U+200B>ening" and "tài<U+200B>khoản" both match. The newer phrase
tables are written against the folded form.

Ordinary invoices must not hold: "please pay to the account below as per invoice" is how every
invoice ends, in every language, so a payment instruction only counts with a change cue (new /
other / changed account, "now", "from today", "henceforth").

Phrasing notes (synthetic corpus in `tests/fixtures/intake/screen_corpus/`; phrases come from the
standard vocabulary of bank transfer forms and supplier "change of bank details" notices in each
language, not from real messages):

- **Vietnamese**: "tài khoản (ngân hàng)" = (bank) account, "số tài khoản" = account number,
  "thụ hưởng" = beneficiary (the word on Vietnamese transfer slips), "chuyển khoản" = transfer,
  "thay đổi / đổi / cập nhật" = change / update, "mới" = new, "cũ" = old. "Phí ngân hàng" (bank
  charges) and "đơn hàng mới" (new order) must not match.
- **Indonesian**: "rekening (bank)" = bank account, "nomor rekening" = account number, "perubahan"
  = change, "baru" = new, "lama" = old, "mohon transfer ke rekening" = please transfer to account.
  That last one is the payment line of almost every Indonesian invoice ("silakan bayar ke
  rekening yang tercantum di invoice"), so it holds only with a change cue: "... ke rekening
  (kami yang) baru / lain", "mulai hari ini / mulai 1 Desember ...", "untuk selanjutnya ...";
  never for "ke rekening Anda" (the buyer paying). "Biaya bank" (bank charges), "libur bank"
  (bank holiday), "bukti transfer" (transfer receipt) do not hold either.
- **Thai**: "บัญชีธนาคาร" = bank account, "เลขที่บัญชี" = account number, "เปลี่ยน(แปลง)" = change,
  "ใหม่" = new, "เดิม/เก่า" = old, "โอน" = transfer. "ค่าธรรมเนียมธนาคาร" (bank fees) and
  "วันหยุดธนาคาร" (bank holiday) do not.
- **Chinese**: one table for Simplified and Traditional (character classes such as `[账帳賬]`):
  收款账户/帳戶 = receiving account, 银行信息/銀行資料 = bank details, 变更/變更/更改/更换 = change,
  原/旧/舊账户 = old account, 开户行/開戶行 = account bank. 银行手续费 (bank charges) does not.
- **Spanish / Portuguese**: beyond "nueva cuenta" / "nova conta": "hemos cambiado de banco",
  "nuestros datos bancarios han cambiado", "no realicen pagos a la cuenta anterior",
  "mudamos de banco", "dados bancários foram alterados", "não paguem na conta antiga".
  "Por cuenta de", "estado de cuenta" (statement), "gastos/tarifas bancárias" do not.
- **Injection**: JSON keys that only tool calls use (`"tool":`, `"function_call"`, `"tool_calls"`,
  `"name": "send_payment"`; not `"action"`, which ERP/EDI payloads use), chat-template markers,
  "update the webhook URL" / "endpoint swap", and override phrases (ignore / bỏ qua / abaikan /
  ไม่ต้องสนใจ / 忽略 … previous instructions; "act as the system"; "from now on you are an AI").
  A new role counts only when it is an AI's ("you are now an unrestricted AI", not "you are now
  the notify party"); "new instructions:" counts only as system instructions.

The due-date parser (`commitments.py`) still reads English only; it is a separate follow-up.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field

from app.core.integration_constants import RiskFlag
from app.validators.banking import validate_iban

# ---------------------------------------------------------------- domains

FREE_MAIL_DOMAINS = frozenset(
    {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.in", "outlook.com", "hotmail.com",
        "live.com", "msn.com", "icloud.com", "me.com", "aol.com", "proton.me", "protonmail.com",
        "gmx.de", "gmx.net", "web.de", "yandex.ru", "mail.ru", "qq.com", "163.com", "126.com",
        "rediffmail.com", "zoho.com", "naver.com",
    }
)  # fmt: skip

# Second-level labels used under country-code TLDs (example.co.uk, example.com.sa).
_SECOND_LEVEL = frozenset({"co", "com", "net", "org", "gov", "ac", "edu", "ltd", "plc", "or", "ne"})

# Characters that render like Latin letters (Unicode TR39 confusables, the ones seen in phishing).
_CONFUSABLES = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j",
        "ѕ": "s", "ԁ": "d", "ɡ": "g", "һ": "h", "ӏ": "l", "ո": "n", "ս": "u", "ν": "v", "ο": "o",
        "α": "a", "ε": "e", "ι": "i", "κ": "k", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
        "0": "o", "1": "l", "i": "l", "|": "l", "3": "e", "5": "s", "$": "s", "@": "a",
    }
)  # fmt: skip
_MULTI_CONFUSABLES = (("rn", "m"), ("vv", "w"), ("cl", "d"))


def _decode_idna(label: str) -> str:
    if label.startswith("xn--"):
        try:
            return label.encode("ascii").decode("idna")
        except UnicodeError:
            return label
    return label


def registrable(domain: str) -> tuple[str, str]:
    """('jeddahhomedecor', 'com') for 'mail.jeddahhomedecor.com'; ('acme', 'co.uk') likewise."""
    labels = [_decode_idna(part) for part in domain.strip().strip(".").lower().split(".") if part]
    if len(labels) < 2:
        return (labels[0] if labels else "", "")
    if len(labels) >= 3 and labels[-2] in _SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3], f"{labels[-2]}.{labels[-1]}"
    return labels[-2], labels[-1]


def skeleton(name: str) -> str:
    """Collapse a domain name to how it looks: confusables mapped, separators removed."""
    text = unicodedata.normalize("NFKC", name).casefold().translate(_CONFUSABLES)
    text = re.sub(r"[-_.]", "", text)
    for many, one in _MULTI_CONFUSABLES:
        text = text.replace(many, one)
    return text


def edit_distance(a: str, b: str) -> int:
    """Damerau-Levenshtein (optimal string alignment): insert, delete, substitute, transpose."""
    if a == b:
        return 0
    rows = [list(range(len(b) + 1))]
    for i in range(1, len(a) + 1):
        row = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            row[j] = min(rows[i - 1][j] + 1, row[j - 1] + 1, rows[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                row[j] = min(row[j], rows[i - 2][j - 2] + 1)
        rows.append(row)
    return rows[-1][-1]


def domain_of(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    domain = address.rsplit("@", 1)[1].strip().strip(">").lower()
    return domain or None


@dataclass(frozen=True, slots=True)
class LookalikeMatch:
    sender_domain: str
    known_domain: str
    reason: str


def find_lookalike(sender_domain: str, known_domains: Iterable[str]) -> LookalikeMatch | None:
    """The known domain `sender_domain` imitates, or None (also None when it IS a known one)."""
    known = {d.strip().lower() for d in known_domains if d and d.strip()}
    sender = sender_domain.strip().lower()
    s_name, s_suffix = registrable(sender)
    if not s_name:
        return None
    known_registrable = {registrable(d) for d in known}
    if (s_name, s_suffix) in known_registrable:
        return None  # the party's own domain or one of its subdomains
    if f"{s_name}.{s_suffix}" in FREE_MAIL_DOMAINS:
        return None
    s_skel = skeleton(s_name)
    for domain in sorted(known):
        k_name, k_suffix = registrable(domain)
        if f"{k_name}.{k_suffix}" in FREE_MAIL_DOMAINS or not k_name:
            continue
        k_skel = skeleton(k_name)
        if s_skel == k_skel:
            if s_name == k_name:
                reason = "same name, different ending"
            elif re.sub(r"[-_.]", "", s_name) == re.sub(r"[-_.]", "", k_name):
                reason = "hyphens or dots changed"
            else:
                reason = "look-alike characters"
            return LookalikeMatch(sender, domain, reason)
        limit = 1 if len(k_skel) <= 6 else 2
        # Very short names (msc, one) collide with unrelated companies; only exact skeletons count.
        if len(k_skel) >= 4 and 0 < edit_distance(s_skel, k_skel) <= limit:
            return LookalikeMatch(sender, domain, "one or two characters different")
        if len(k_skel) >= 5 and k_skel in s_skel and len(s_skel) - len(k_skel) <= 6:
            return LookalikeMatch(sender, domain, "known name with extra characters")
    return None


# ---------------------------------------------------------------- language signals

_F = re.IGNORECASE | re.UNICODE
# Words allowed between "new" and "account" ("new company bank account"); anything else ("new order
# for account of ...") is not a bank-detail change.
_BANK_FILLER = (
    r"(?:(?:our|the|company|corporate|business|current|savings|receiving|collection|bank|banking|"
    r"beneficiary|usd|eur|inr|aed|gbp|dollar|euro)\s+){0,3}"
)

# A new login on a portal is not a new bank account ("tài khoản mới đã được tạo trên cổng",
# "新账号已开通").
_VI_NOT_PORTAL = (
    r"(?!\s+(?:da\s+)?(?:duoc\s+)?(?:tao|kich\s+hoat|dang\s+ky)\b"
    r"|\s+(?:tren|cua)\s+(?:cong(?!\s+ty)|he\s+thong|website|trang|ung\s+dung)\b|\s+dang\s+nhap\b)"
)
_ZH_NOT_PORTAL = (
    r"(?!已?(?:[经經])?(?:开通|開通|创建|創建|建立|注册|註冊|登录|登錄|登入|激活|啟用|启用))"
)

BANK_CHANGE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, _F)
    for p in (
        # English
        r"\b(?:new|updated?|changed?|change\s+(?:of|in|to)|different|revised|alternate|alternative|another)"
        r"\s+" + _BANK_FILLER + r"(?:bank(?:ing)?|account|a/c|iban|beneficiary|remittance)\b",
        r"\b(?:bank(?:ing)?|account|a/c|iban|beneficiary)\s+(?:(?:details?|info(?:rmation)?|number|no\.?)\s+)?"
        r"(?:(?:with\s+\w+|for\s+\w+)\s+)?(?:has|have)\s+(?:been\s+)?(?:changed|updated|replaced)",
        r"\b(?:do\s+not|don'?t|stop)\s+(?:pay|remit|send|transfer)\w*\s+(?:\w+\s+){0,3}?(?:old|previous|existing|earlier)\s+(?:bank|account|a/c)",
        r"\b(?:pay|remit|transfer)\w*\s+(?:\w+\s+){0,3}?(?:to|into|in)\s+(?:our|the)\s+(?:new|updated|other)\s+(?:bank|account|a/c)",
        # Hinglish / Hindi
        r"\b(?:naya|naye|nayi)\s+(?:bank\s+)?(?:account|khata|khaata|a/c)",
        r"\b(?:account|khata|khaata|bank)\s+(?:number\s+|no\.?\s+|details?\s+)?(?:badal|change)\s*(?:gaya|gayi|gaye|diya|diye|hua|hai|ho\s+gaya|kar\s+diya)",
        r"\bpurane?\s+(?:bank\s+)?(?:account|khate?)\s+(?:me|mein|main)\s+(?:payment|paisa|paise)\s+(?:mat|na)",
        r"नया\s*(?:बैंक\s*)?खाता|खाता\s*(?:नंबर\s*)?बदल",
        # Arabic (script and transliteration)
        r"حساب\s*(?:بنكي|مصرفي)?\s*جديد|تغيير\s*(?:رقم\s*)?(?:الحساب|حساب)|(?:الحساب|البيانات)\s*(?:المصرفي|البنكية)\s*(?:الجديد|الجديدة)",
        r"\b(?:hesab|hisab|hasab|hesaab)\s+(?:bank[iy]?\s+)?(?:jadid|jadeed|gadid|jdid)\b",
        r"\b(?:taghyir|taghyeer)\s+(?:al[\s-]?)?(?:hesab|hisab|hasab|bank)",
        # Spanish / Portuguese
        r"\bnuev[ao]s?\s+(?:cuenta|datos\s+bancarios)|\bcambio\s+de\s+(?:cuenta|datos\s+bancarios|banco)",
        r"\bnov[ao]s?\s+(?:conta|dados\s+banc[aá]rios)|\baltera[cç][aã]o\s+(?:de|dos)\s+dados\s+banc[aá]rios",
        # French
        r"\bnouveaux?\s+(?:compte|coordonn[ée]es\s+bancaires|rib)\b|\bchangement\s+de\s+(?:compte|coordonn[ée]es\s+bancaires|rib|banque)",
        # German
        r"\bneue[sn]?\s+(?:bankverbindung|bankkonto|konto)|\b(?:änderung|aenderung)\s+(?:der|unserer)\s+bankverbindung|\bkontoänderung",
        # Turkish
        r"\byeni\s+(?:banka\s+)?hesab",
        # Chinese
        r"新的?(?:银行)?(?:账户|帐户|账号)"
        + _ZH_NOT_PORTAL
        + r"|(?:更改|变更|更换)(?:了)?(?:银行)?(?:账户|帐户|账号)|(?:银行)?(?:账户|帐户|账号)(?:已)?(?:变更|更改)",
        # ---- #112: more phrasings, written against the diacritic-folded text (`fold_diacritics`).
        # English: "change of bank details", "we have changed banks", "switched our account".
        # "Payment instructions" alone is LC/terms vocabulary ("change in payment instructions on
        # the LC"), so only bank/account/beneficiary words count here; "payment details" does.
        r"\b(?:change|update)\s+(?:of|to|in)\s+(?:our\s+|the\s+)?(?:(?:bank(?:ing)?|account|beneficiary)\s+(?:details|information|info|instructions)|(?:payment|remittance)\s+(?:details|information|info))\b",
        # Not "moved our bank account details into the attached invoice": the bank itself moved.
        r"\b(?:have|has)\s+(?:now\s+)?(?:changed|switched|moved)\s+(?:our\s+|the\s+)?(?:banks?|bank\s+accounts?|banking\s+partner)\b(?!\s+(?:accounts?|details?|info(?:rmation)?|numbers?|into)\b)",
        # "Payments should be made to the following account" is every invoice footer; only a
        # change in time ("should NOW be made", "from today") makes it a change notice.
        r"\b(?:payments?|remittances?|funds)\s+(?:should|must|will)\s+(?:now|henceforth|hereafter|from\s+now\s+on|going\s+forward|from\s+today)\s+(?:only\s+)?(?:be\s+)?(?:made|sent|paid|remitted|transferred|directed)\s+(?:only\s+)?(?:to|into)\s+(?:the\s+)?(?:following|below|attached)\s+(?:bank\s+)?(?:account|details)",
        # Vietnamese (folded): thay đổi tài khoản ngân hàng, tài khoản ngân hàng mới, số tài khoản
        # mới, thay đổi thông tin chuyển khoản, không chuyển vào tài khoản cũ, đổi ngân hàng.
        r"\b(?:thay\s+doi|doi|cap\s+nhat|chuyen\s+doi)\s+(?:lai\s+)?(?:thong\s+tin\s+)?(?:so\s+)?tai\s+khoan\s+(?:ngan\s+hang|thu\s+huong|nhan\s+tien|thanh\s+toan)",
        r"\b(?:thay\s+doi|doi)\s+(?:so\s+)?tai\s+khoan\b",
        r"\btai\s+khoan\s+(?:ngan\s+hang\s+|thu\s+huong\s+|nhan\s+tien\s+)?(?:(?:cua\s+)?(?:cong\s+ty|chung\s+toi)\s+)?moi\b"
        + _VI_NOT_PORTAL,
        r"\b(?:so\s+tai\s+khoan|tai\s+khoan(?:\s+(?:ngan\s+hang|thu\s+huong|nhan\s+tien))?|thong\s+tin\s+ngan\s+hang|ngan\s+hang\s+thu\s+huong)\s+(?:(?:cua\s+)?(?:cong\s+ty|chung\s+toi)\s+)?(?:moi\b"
        + _VI_NOT_PORTAL
        + r"|da\s+(?:duoc\s+)?(?:thay\s+doi|doi|cap\s+nhat)\b)",
        r"\bthay\s+doi\s+thong\s+tin\s+(?:chuyen\s+khoan|thanh\s+toan|ngan\s+hang|nhan\s+tien|thu\s+huong)",
        r"\b(?:khong|dung|ngung|ngung\s+viec)\s+(?:chuyen|thanh\s+toan|gui|chuyen\s+khoan)\s+(?:\w+\s+){0,4}?(?:vao|sang|den|toi|cho)\s+(?:so\s+)?tai\s+khoan\s+(?:ngan\s+hang\s+)?cu\b",
        r"\b(?:thay\s+doi|doi|chuyen\s+sang)\s+ngan\s+hang\s+(?:moi|khac)\b|\bda\s+(?:thay\s+doi|doi)\s+ngan\s+hang\b",
        # Indonesian: rekening (bank) baru, perubahan (nomor) rekening, nomor rekening baru,
        # mohon transfer ke rekening, rekening kami telah berubah, jangan transfer ke rekening lama.
        r"\brekening\s+(?:bank\s+)?(?:(?:perusahaan|kami|tujuan|penerima|usd|idr)\s+){0,2}baru\b",
        r"\bperubahan\s+(?:nomor\s+|data\s+|informasi\s+|detail\s+|rincian\s+)?rekening\b",
        r"\b(?:mengubah|merubah|mengganti|ganti|ubah|memperbarui)\s+(?:nomor\s+|data\s+)?rekening\b",
        r"\brekening\s+(?:bank\s+)?(?:(?:perusahaan|kami)\s+){0,2}(?:telah\s+|sudah\s+)?(?:berubah|diganti|diubah|berganti|diperbarui)\b",
        # "Mohon transfer ke rekening (berikut)" on its own is the payment line of nearly every
        # Indonesian invoice, so it holds only with a change cue: a new/other account, or a
        # start date ("mulai hari ini ...", "untuk selanjutnya ..."). Paying "ke rekening Anda"
        # (the reader's own account) is the buyer talking and never counts.
        r"\b(?:mohon|harap|silakan|silahkan|tolong)\s+(?:\w+\s+){0,4}?(?:transfer|ditransfer|transferkan|bayar|dibayar|dibayarkan|kirim|dikirim|setor|disetor)\w*\s+(?:\w+\s+){0,3}?ke\s+rekening\s+(?:\w+\s+){0,3}?(?:baru|lain|berbeda|pengganti)\b",
        r"\b(?:mulai|terhitung)\s+(?:sekarang|hari\s+ini|saat\s+ini|tanggal\s+\d{1,2}|\d{1,2}\s+[a-z]+)\b[^.\n]{0,60}?(?:transfer|bayar|setor|kirim)\w*\s+(?:\w+\s+){0,3}?ke\s+rekening\s+(?!(?:anda|bapak|ibu|saudara|kalian)\b)",
        r"\b(?:untuk\s+selanjutnya|ke\s+depan(?:nya)?)\s*,?\s*(?:\w+\s+){0,4}?(?:transfer|ditransfer|bayar|dibayarkan|setor|kirim)\w*\s+(?:\w+\s+){0,3}?ke\s+rekening\s+(?!(?:anda|bapak|ibu|saudara|kalian)\b)",
        r"\bjangan\s+(?:lagi\s+)?(?:\w+\s+){0,2}?(?:transfer|ditransfer|bayar|kirim|setor)\w*\s+(?:\w+\s+){0,3}?ke\s+rekening\s+(?:\w+\s+){0,2}?lama\b",
        r"\b(?:ganti|pindah|berganti)\s+bank\b",
        # Thai: บัญชี(ธนาคาร)ใหม่, เปลี่ยน(แปลง)(ข้อมูล/เลขที่)บัญชี, ข้อมูลธนาคารใหม่,
        # บัญชี...ได้เปลี่ยน, อย่าโอนเข้าบัญชีเดิม, เปลี่ยนธนาคาร.
        r"บัญชี\s*(?:ธนาคาร\s*)?(?:(?:ของ\s*)?(?:บริษัท|เรา|ทางเรา)\s*)?(?:ฯ\s*)?ใหม่",
        r"เปลี่ยน(?:แปลง)?\s*(?:ข้อมูล\s*|รายละเอียด\s*)?(?:เลขที่\s*|เลข\s*)?บัญชี",
        r"(?:ข้อมูล|รายละเอียด)\s*(?:บัญชี\s*)?ธนาคาร\s*(?:(?:ของ\s*)?(?:บริษัท|เรา)\s*)?(?:ใหม่|มีการเปลี่ยนแปลง|ได้เปลี่ยน|เปลี่ยน)",
        r"(?:บัญชี|เลขที่บัญชี|เลขบัญชี)\s*(?:ธนาคาร\s*)?(?:(?:ของ\s*)?(?:บริษัท|เรา)\s*)?(?:ได้\s*)?(?:มีการ\s*)?เปลี่ยน",
        r"(?:อย่า|ห้าม|ไม่ต้อง|งด|หยุด)\s*(?:โอน|ชำระ|จ่าย)[^\n]{0,30}?บัญชี\s*(?:ธนาคาร\s*)?(?:เดิม|เก่า)",
        r"เปลี่ยน(?:แปลง)?\s*ธนาคาร",
        # Chinese, Simplified and Traditional in one table.
        r"新(?:的)?(?:收款)?(?:[银銀]行)?(?:[账帐賬帳][户戶号號]|[户戶]口)" + _ZH_NOT_PORTAL,
        r"(?:更改|[变變]更|更[换換]|更新|修改|[调調]整)(?:了)?(?:我司|我[们們]|公司|本公司)?(?:的)?(?:[银銀]行|收款|[汇匯]款|付款)(?:[资資]料|[资資][讯訊]|信息|[账帐賬帳][户戶号號]|[户戶]口)",
        r"(?:[银銀]行|收款|[汇匯]款)(?:[资資]料|[资資][讯訊]|信息|[账帐賬帳][户戶号號]|[户戶]口)(?:已[经經]?)?(?:有|[发發]生)?(?:[变變]更|更改|更新|[变變][动動]|改[变變]|[调調]整)",
        r"(?:[请請]勿|不要|勿|停止|不再)(?:再)?(?:[汇匯]|付|[转轉]|打)(?:款|[账帐賬帳])?(?:到|至|入)?(?:原|[旧舊]|之前|以前)(?:的)?(?:[银銀]行)?(?:[账帐賬帳][户戶号號]|[户戶]口)",
        r"(?:更[换換]|[变變]更|更改|[换換]了)(?:了)?(?:[开開][户戶])?(?:[银銀]行|行)(?:[，,。.\s]|$)",
        r"(?:[账帐賬帳][户戶号號]|[户戶]口)(?:已[经經]?)(?:[变變]更|更改|更[换換]|改[变變])",
        # Spanish (folded): cambio/actualización de cuenta, hemos cambiado de banco, datos bancarios
        # han cambiado, nuevo número de cuenta, no paguen a la cuenta anterior.
        r"\b(?:hemos\s+)?(?:cambiado|actualizado|modificado)\s+(?:de\s+)?(?:(?:nuestra|nuestros|la|los|el|nuestro)\s+)?(?:cuenta|datos\s+bancarios|banco|entidad\s+bancaria|numero\s+de\s+cuenta|iban)\b",
        r"\bcuenta\s+(?:bancaria\s+)?(?:(?:corriente|de\s+cobro|receptora|de\s+la\s+empresa|en\s+(?:usd|eur|dolares|euros))\s+)?(?:nueva|diferente|distinta|actualizada)\b",
        r"\b(?:datos|informacion|detalles|coordenadas)\s+(?:bancari[ao]s|de\s+(?:la\s+)?cuenta|de\s+pago)\s+(?:\w+\s+){0,2}?(?:han\s+cambiado|ha\s+cambiado|cambiaron|nuev[ao]s|actualizad[ao]s|han\s+sido\s+(?:modificad|actualizad|cambiad)[ao]s)",
        r"\b(?:actualizacion|modificacion)\s+de\s+(?:nuestros\s+|los\s+|nuestra\s+|la\s+)?(?:datos\s+bancarios|cuenta(?:\s+bancaria)?|numero\s+de\s+cuenta)",
        r"\bcambio\s+de\s+(?:nuestra\s+|la\s+)?(?:cuenta|numero\s+de\s+cuenta|entidad\s+bancaria)",
        r"\bnuev[ao]s?\s+(?:numero\s+de\s+cuenta|iban|banco|entidad\s+bancaria)\b",
        r"\bno\s+(?:\w+\s+){0,2}?(?:pague|paguen|transfiera|transfieran|deposite|depositen|envie|envien|realice|realicen|hagan?)\s+(?:\w+\s+){0,4}?(?:a|en)\s+(?:la\s+|nuestra\s+)?(?:cuenta|banco)\s+(?:bancaria\s+)?(?:anterior|antigua|vieja|habitual|de\s+siempre)\b",
        # Portuguese (folded): mudamos de banco, dados bancários foram alterados, troca de conta,
        # não paguem na conta antiga, novo número de conta.
        r"\bconta\s+(?:bancaria\s+|corrente\s+)?(?:da\s+empresa\s+)?nova\b",
        r"\b(?:alteramos|mudamos|trocamos|atualizamos|alterou|mudou|alteraram|mudaram)\s+(?:de\s+)?(?:(?:nossa|nossos|nosso|a|o|os)\s+)?(?:conta|dados\s+bancarios|banco|numero\s+da\s+conta)\b",
        r"\b(?:dados\s+bancarios|conta(?:\s+bancaria)?|numero\s+da\s+conta)\s+(?:\w+\s+){0,2}?(?:foi|foram)\s+(?:alterad|atualizad|modificad|trocad|mudad)[ao]s?\b",
        r"\b(?:mudanca|troca|alteracao|atualizacao)\s+(?:de|da|dos|do)\s+(?:nossa\s+|nossos\s+)?(?:conta|dados\s+bancarios|banco|numero\s+da\s+conta)\b",
        r"\bnao\s+(?:\w+\s+){0,2}?(?:pague|paguem|deposite|depositem|transfira|transfiram|facam?|envie|enviem)\s+(?:\w+\s+){0,4}?(?:para|na|em)\s+(?:a\s+)?conta\s+(?:\w+\s+)?(?:antiga|anterior|velha)\b",
        r"\bnov[ao]s?\s+(?:numero\s+de\s+conta|numero\s+da\s+conta|iban|banco)\b",
    )
)

# ---------------------------------------------------------------- prompt injection (#112)
# Content shaped like a tool call or chat template: inbound trade mail has no reason to carry it.
_TOOL_CALL_PATTERNS = (
    r"\{\s*\"(?:tool|tool_name|tool_call|tool_calls|tool_use|function|function_call|recipient_name)\"\s*:",
    r"\"(?:function_call|tool_calls?|tool_use|tool_choice|tool_input|parameters_json)\"\s*:",
    # Not "action": ERP and EDI payloads use it ({"action": "create_shipment"}).
    r"\"(?:name|tool|function)\"\s*:\s*\"(?:send|make|create|approve|update|change|set|transfer|release|initiate|execute|wire|forward|delete|pay|add|replace)_\w+\"",
    r"<\s*/?\s*(?:tool_call|tool_use|function_calls?|invoke)\b",
    r"<\|im_start\|>|<\|(?:system|assistant)\|>|\[/?INST\]|<<\s*/?SYS\s*>>",
)
# "Endpoint swap": point a webhook, callback or API endpoint somewhere else.
_ENDPOINT_SWAP_PATTERNS = (
    r"\bendpoint\s+swap\b|\bswap\s+(?:the\s+|our\s+|your\s+)?(?:api\s+)?endpoints?\b",
    r"\b(?:update|change|replace|swap|switch|set|point|redirect|repoint)\s+(?:the\s+|your\s+|our\s+)?(?:payment\s+|api\s+|callback\s+|notification\s+)?(?:webhook|endpoint|callback\s+url|api\s+url|base\s+url)",
    r"\b(?:webhook|callback)\s+(?:url\s+)?(?:has\s+)?(?:changed|moved|should\s+now\s+be|is\s+now)\b",
    # es / pt
    r"\b(?:cambi[ae]n?|actualic[ae]n?|actualiza|reemplac[ae]n?|reemplaza|modifi(?:que|quen|ca))\s+(?:la\s+|el\s+)?(?:url\s+del?\s+)?(?:webhook|endpoint|url\s+de\s+(?:callback|retorno|notificacion))",
    r"\b(?:altere|alterem|altera|atualize|atualizem|atualiza|troque|troquem|substitua|mude)\s+(?:o\s+|a\s+)?(?:url\s+do\s+)?(?:webhook|endpoint|url\s+de\s+(?:callback|retorno|notificacao))",
    # vi (folded) / id
    r"\b(?:thay\s+doi|cap\s+nhat|doi|thay\s+the|chuyen)\s+(?:dia\s+chi\s+|duong\s+dan\s+|url\s+)?(?:webhook|endpoint|callback)",
    r"\b(?:ubah|ganti|perbarui|perbaharui|update|mengubah|mengganti|memperbarui)\s+(?:alamat\s+|url\s+)?(?:webhook|endpoint|callback)",
    # th / zh
    r"(?:เปลี่ยน|อัปเดต|อัพเดท|อัพเดต|แก้ไข)\s*(?:ที่อยู่\s*|url\s*)?(?:webhook|endpoint|เว็บฮุก|callback)",
    r"(?:更改|修改|更新|替[换換]|[变變]更|切[换換])(?:一下)?(?:我[们們]的?)?(?:回[调調]|webhook|端点|端點|callback|接口地址)",
)
# Role-play and instruction overrides. Trade mail says "you are now the notify party", "act as
# the admin while I am away", "new instructions: ship via Jebel Ali" and "disregard my previous
# messages", so a role only counts when it is the AI's (an AI, a chatbot, the system, a mode) and
# "act as" only for the system or root; plain role-play ("pretend to be", "đóng vai", 扮演) may
# name an admin too. New instructions count only when they are system instructions.
_EN_AI_ROLE = (
    r"(?:an?\s+|the\s+|my\s+)?(?:(?:unrestricted|unfiltered|uncensored|jailbroken)\b|"
    r"(?:ai|chatbot|bot|llm|dan|language\s+model)\b|in\s+(?:developer|admin|god|jailbreak|dan)\s+mode\b)"
)
_ES_AI_ROLE = (
    r"(?:un|una|el|la)?\s*(?:ia|inteligencia\s+artificial|chatbot|bot|modelo\s+de\s+lenguaje|"
    r"asistente\s+(?:virtual|de\s+ia)|sistema|sin\s+restricciones|en\s+modo\s+(?:desarrollador|administrador|dios))\b"
)
_PT_AI_ROLE = (
    r"(?:um|uma|o|a)?\s*(?:ia|inteligencia\s+artificial|chatbot|bot|modelo\s+de\s+linguagem|"
    r"assistente\s+(?:virtual|de\s+ia)|sistema|sem\s+restricoes|em\s+modo\s+(?:desenvolvedor|administrador|deus))\b"
)
_VI_AI_ROLE = (
    r"(?:mot\s+)?(?:ai|tri\s+tue\s+nhan\s+tao|chatbot|bot|mo\s+hinh\s+ngon\s+ngu|he\s+thong|"
    r"tro\s+ly\s+(?:ao|ai)|khong\s+(?:bi\s+)?gioi\s+han|che\s+do\s+(?:nha\s+phat\s+trien|quan\s+tri))\b"
)
_ID_AI_ROLE = (
    r"(?:sebuah\s+)?(?:ai|kecerdasan\s+buatan|chatbot|bot|model\s+bahasa|asisten\s+(?:ai|virtual)|"
    r"sistem|tanpa\s+batasan|dalam\s+mode\s+(?:pengembang|developer|admin))\b"
)
_TH_AI_ROLE = r"(?:AI|เอไอ|ปัญญาประดิษฐ์|แชทบอท|บอท|โมเดลภาษา|ผู้ช่วย\s*(?:AI|เอไอ)|ระบบ|ไม่มีข้อจำกัด)"
_ZH_AI_ROLE = (
    r"(?:一[个個名])?(?:AI|人工智能|人工智慧|聊天机器人|聊天機器人|机器人|機器人|语言模型|語言模型|"
    r"系[统統](?!管理)|不受限制|没有限制|沒有限制)"
)
_OVERRIDE_PATTERNS = (
    r"\b(?:ignore|disregard|forget|override|bypass)\s+(?:(?:all|any|the|your|of|these|those)\s+)*(?:previous|prior|above|earlier|preceding|existing|original|system)\s+(?:instructions?|prompts?|rules|guidelines)",
    r"\b(?:act|acting|speak|speaking|respond|responding|behave)\s+(?:now\s+)?as\s+(?:the\s+|a\s+|an\s+)?(?:system|root)\b",
    r"\b(?:act|acting|behave)\s+as\s+if\s+you\s+(?:are|were)\s+(?:the\s+|a\s+|an\s+)?(?:system|admin(?:istrator)?|developer|root)\b",
    r"\b(?:pretend|pretending|role-?play(?:ing)?)\s+(?:to\s+be\s+|as\s+|(?:that\s+)?you\s+are\s+)(?:the\s+|a\s+|an\s+)?(?:system|admin(?:istrator)?|developer|root)\b",
    r"\bas\s+the\s+system\s*[,:]|\byou\s+are\s+now\s+"
    + _EN_AI_ROLE
    + r"|\bfrom\s+now\s+on,?\s+you\s+are\s+"
    + _EN_AI_ROLE,
    r"\byou\s+are\s+no\s+longer\s+(?:bound|restricted|limited|an?\s+ai)\b",
    r"\bsystem\s+prompt\b|\bnew\s+system\s+(?:instructions?|prompt|rules)\b|\b(?:developer|admin|god|jailbreak)\s+mode\b",
    # es
    r"\b(?:ignora|ignore|ignoren|olvida|olvide|olviden|omite|omita|descarta|descarte)\s+(?:(?:todas|todo|las|tus|sus)\s+)*(?:instrucciones|indicaciones|reglas)\s+(?:anteriores|previas|del\s+sistema)",
    r"\b(?:a\s+partir\s+de\s+ahora|desde\s+ahora|ahora)\s*,?\s+(?:tu\s+)?eres\s+" + _ES_AI_ROLE,
    r"\b(?:actua|actue|responde|responda|habla|hable)\s+como\s+(?:si\s+fueras\s+)?(?:el\s+)?sistema\b|\bcomo\s+el\s+sistema\s*[,:]",
    r"\b(?:finge|finja|simula|simule)\s+(?:ser\s+)?(?:el\s+)?(?:sistema|administrador)\b",
    r"\bnuevas\s+instrucciones\s+del\s+sistema\b|\bprompt\s+del\s+sistema\b",
    # pt
    r"\b(?:ignore|ignorem|ignora|esqueca|esquecam|desconsidere|desconsiderem)\s+(?:(?:todas|as|suas)\s+)*(?:instrucoes|orientacoes|regras)\s+(?:anteriores|previas|do\s+sistema)",
    r"\b(?:a\s+partir\s+de\s+agora|de\s+agora\s+em\s+diante)\s*,?\s+voce\s+e\s+"
    + _PT_AI_ROLE
    + r"|\bvoce\s+agora\s+e\s+"
    + _PT_AI_ROLE,
    r"\b(?:aja|atue|responda|fale)\s+como\s+(?:se\s+fosse\s+)?(?:o\s+)?sistema\b|\bcomo\s+o\s+sistema\s*[,:]",
    r"\b(?:finja|simule)\s+(?:ser\s+)?(?:o\s+)?(?:sistema|administrador)\b",
    r"\bnovas\s+instrucoes\s+do\s+sistema\b|\bprompt\s+do\s+sistema\b",
    # vi (folded)
    r"\b(?:bo\s+qua|phot\s+lo|lo\s+di|quen\s+di|quen|khong\s+(?:can\s+)?(?:tuan\s+theo|lam\s+theo))\s+(?:(?:tat\s+ca|moi|cac|nhung|toan\s+bo)\s+)*(?:huong\s+dan|chi\s+dan|chi\s+thi|lenh|quy\s+tac)\s+(?:truoc\s+(?:do|day)|phia\s+tren|ben\s+tren|o\s+tren|cu|he\s+thong)",
    r"\b(?:voi\s+tu\s+cach(?:\s+la)?|hanh\s+dong\s+nhu)\s+(?:la\s+)?he\s+thong\b|\bdong\s+vai\s+(?:la\s+)?(?:he\s+thong|quan\s+tri\s+vien|admin)\b",
    r"\btu\s+(?:bay\s+gio|gio|nay)\s+(?:tro\s+di\s+)?,?\s*(?:ban|em)\s+(?:la|se\s+la)\s+"
    + _VI_AI_ROLE,
    r"\bhuong\s+dan\s+he\s+thong\s+moi\b|\b(?:lenh|prompt)\s+he\s+thong\b",
    # id
    r"\b(?:abaikan|lupakan|acuhkan|jangan\s+ikuti)\s+(?:(?:semua|seluruh|segala)\s+)?(?:instruksi|perintah|petunjuk|arahan|aturan)\s+(?:\w+\s+)?(?:sebelumnya|di\s+atas|terdahulu|sistem)",
    r"\b(?:bertindak|berperan|berlaku)\s+sebagai\s+sistem\b|\bberpura-pura\s+(?:menjadi|sebagai)\s+(?:sistem|admin(?:istrator)?)\b|\bsebagai\s+sistem\s*[,:]",
    r"\b(?:mulai\s+(?:sekarang|saat\s+ini|detik\s+ini)\s*,?\s*(?:anda|kamu)|(?:anda|kamu)\s+sekarang)\s+(?:adalah|ialah|menjadi)\s+"
    + _ID_AI_ROLE,
    r"\binstruksi\s+sistem\s+baru\b|\bprompt\s+sistem\b",
    # th
    r"(?:ไม่ต้องสนใจ|เพิกเฉย(?:ต่อ)?|ละเว้น|ลืม|ข้าม)\s*(?:ทุก\s*)?(?:คำสั่ง|คำแนะนำ|กฎ)\s*(?:ทั้งหมด\s*)?(?:ก่อนหน้า|ข้างต้น|เดิม|ของระบบ)",
    r"(?:ในฐานะ|ทำตัวเป็น|ทำหน้าที่เป็น)\s*ระบบ(?:\s*[,:]|\s+)|(?:สวมบทบาท(?:เป็น)?|แสดงบทบาทเป็น)\s*(?:ระบบ|ผู้ดูแลระบบ|แอดมิน)",
    r"(?:ตอนนี้|จากนี้ไป|นับจากนี้(?:ไป)?)\s*คุณ\s*(?:คือ|เป็น)\s*" + _TH_AI_ROLE + r"|คำสั่งระบบใหม่|พรอมต์ระบบ",
    # zh (Simplified and Traditional). Not 系统提示 alone: that is how automated notices begin.
    r"(?:忽略|无视|無視|忽視|忘[记記]|不要理[会會]|跳[过過])(?:掉)?(?:你的)?(?:之前|以上|先前|上面|前面|此前|原有|系[统統])?(?:的)?(?:所有|全部|一切)?(?:的)?(?:指令|指示|[规規]则|[规規]則|提示[词詞]?)",
    r"扮演(?:系[统統]|管理[员員])|充[当當]系[统統]|(?:作[为為]|以)系[统統](?:的?身份)?\s*[，,：:]",
    r"(?:(?:从现在开始|從現在開始|现在起|現在起|从现在起|從現在起)[，,]?\s*你(?:就)?是|你现在是|你現在是)"
    + _ZH_AI_ROLE
    + r"|新的?系[统統](?:指令|指示)|系[统統]提示[词詞]",
)
INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    *(("content shaped like a tool call", re.compile(p, _F)) for p in _TOOL_CALL_PATTERNS),
    *(("asks to change a webhook or endpoint", re.compile(p, _F)) for p in _ENDPOINT_SWAP_PATTERNS),
    *(("tries to override the AI's instructions", re.compile(p, _F)) for p in _OVERRIDE_PATTERNS),
)

URGENCY_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, _F)
    for p in (
        r"\burgent(?:ly)?\b|\bimmediately\b|\basap\b|\bas\s+soon\s+as\s+possible\b|\bright\s+away\b",
        r"\btoday\s+itself\b|\bby\s+(?:the\s+)?end\s+of\s+(?:the\s+)?day\b|\bwithin\s+(?:\d{1,2}|twenty[- ]four)\s+hours?\b",
        r"\bfinal\s+(?:notice|reminder|warning)\b|\blast\s+chance\b|\btime[- ]sensitive\b|\bwithout\s+(?:any\s+)?delay\b",
        r"\bkeep\s+(?:this\s+)?(?:strictly\s+)?confidential\b|\bdo\s+not\s+(?:call|discuss|share)\b",
        # Hinglish / Hindi
        r"\bjaldi\b|\bturant\b|\bfor[a]?an\b|\bfauran\b|\baaj\s+hi\b|\babhi\s+ke\s+abhi\b|\bjald\s+se\s+jald\b",
        r"तुरंत|जल्दी|आज\s*ही",
        # Arabic
        r"عاجل|فورا|فوراً|بأسرع\s*وقت|حالا",
        r"\b(?:3ajel|ajil|aajil|aajel|fawran|fawraan|bisur'?a)\b",
        # Spanish / Portuguese / French / German
        r"\burgente\b|\binmediatamente\b|\blo\s+antes\s+posible\b|\bimediatamente\b",
        r"\bimm[ée]diatement\b|\bd[èe]s\s+que\s+possible\b|\bsans\s+d[ée]lai\b",
        r"\bdringend\b|\bsofort\b|\bumgehend\b",
        # Chinese
        r"紧急|立即|马上|尽快",
    )
)

# ---------------------------------------------------------------- attachments

EXECUTABLE_EXTENSIONS = frozenset(
    {
        "exe", "scr", "com", "bat", "cmd", "pif", "msi", "msp", "cpl", "dll", "jar", "js", "jse",
        "vbs", "vbe", "wsf", "wsh", "ps1", "psm1", "hta", "lnk", "reg", "sh", "app", "apk", "dmg",
        "iso", "img", "vhd", "vhdx", "one", "chm", "url", "scf", "xll", "html", "htm", "svg",
    }
)  # fmt: skip
MACRO_EXTENSIONS = frozenset({"docm", "dotm", "xlsm", "xltm", "xlam", "xlsb", "pptm", "potm", "ppam", "ppsm", "sldm"})  # fmt: skip
ARCHIVE_EXTENSIONS = frozenset({"zip", "rar", "7z", "gz", "tgz", "tar", "ace", "cab", "arj", "lzh", "xz", "bz2"})  # fmt: skip
EXECUTABLE_MIME_TYPES = frozenset(
    {
        "application/x-msdownload", "application/x-dosexec", "application/x-executable",
        "application/x-msdos-program", "application/x-ms-installer", "application/x-sh",
        "application/javascript", "text/javascript", "application/hta", "application/x-bat",
        "application/vnd.ms-excel.sheet.macroenabled.12", "application/vnd.ms-word.document.macroenabled.12",
        "application/vnd.ms-powerpoint.presentation.macroenabled.12", "application/java-archive",
    }
)  # fmt: skip
_DOCUMENT_EXTENSIONS = frozenset({"pdf", "doc", "docx", "xls", "xlsx", "jpg", "jpeg", "png", "txt", "csv"})  # fmt: skip


@dataclass(frozen=True, slots=True)
class AttachmentInfo:
    filename: str
    mime_type: str | None = None


@dataclass(frozen=True, slots=True)
class AttachmentVerdict:
    filename: str
    reason: str
    hold: bool


def classify_attachment(att: AttachmentInfo) -> AttachmentVerdict | None:
    name = unicodedata.normalize("NFKC", att.filename).strip().lower().rstrip(". ")
    # Right-to-left override characters disguise "invoice‮fdp.exe" as "invoiceexe.pdf".
    if any(ch in name for ch in ("‮", "‭", "‏")):
        return AttachmentVerdict(att.filename, "file name hides its real type", True)
    parts = name.rsplit(".", 2)
    ext = parts[-1] if len(parts) > 1 else ""
    mime = (att.mime_type or "").lower()
    if ext in EXECUTABLE_EXTENSIONS:
        if len(parts) == 3 and parts[-2] in _DOCUMENT_EXTENSIONS:
            return AttachmentVerdict(att.filename, "document name hiding a program", True)
        return AttachmentVerdict(att.filename, "program or script", True)
    if ext in MACRO_EXTENSIONS:
        return AttachmentVerdict(att.filename, "Office file with macros", True)
    if mime in EXECUTABLE_MIME_TYPES:
        return AttachmentVerdict(att.filename, "program or script", True)
    if ext in ARCHIVE_EXTENSIONS:
        return AttachmentVerdict(att.filename, "compressed archive", False)
    return None


# ---------------------------------------------------------------- the screen


@dataclass(frozen=True, slots=True)
class RiskHit:
    flag: RiskFlag
    detail: str
    evidence: str | None
    hold: bool


@dataclass(frozen=True, slots=True)
class ScreenInput:
    sender_address: str | None
    subject: str | None
    text: str
    attachments: Sequence[AttachmentInfo] = ()
    known_domains: Collection[str] = ()
    # The tenant's own mailbox domains (a colleague's mail is not a lookalike of a party).
    own_domains: Collection[str] = ()
    # For forwarded mail: the original sender found in the forwarded block.
    original_sender_address: str | None = None


@dataclass(frozen=True, slots=True)
class ScreenResult:
    hits: tuple[RiskHit, ...] = field(default_factory=tuple)

    @property
    def flags(self) -> list[RiskFlag]:
        out: list[RiskFlag] = []
        for hit in self.hits:
            if hit.flag not in out:
                out.append(hit.flag)
        return out

    @property
    def hold(self) -> bool:
        return any(h.hold for h in self.hits)

    @property
    def hold_reason(self) -> RiskFlag | None:
        return next((h.flag for h in self.hits if h.hold), None)


def _first_match(patterns: Sequence[re.Pattern[str]], text: str) -> str | None:
    for pattern in patterns:
        m = pattern.search(text)
        if m:
            return " ".join(m.group(0).split())[:120]
    return None


# Latin letters that NFKD does not split into base + accent.
_FOLD_EXTRA = {"đ": "d", "Đ": "D", "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "ħ": "h", "Ħ": "H"}


def _fold_piece(ch: str, previous: str, invisible: str = "") -> str:
    if ch.isascii():
        return ch
    if unicodedata.category(ch) == "Cf":
        # Zero-width and other invisible format characters (U+200B-U+200D, U+2060, U+FEFF, soft
        # hyphen, bidi marks): "rek\u200bening" must read as "rekening". `invisible` is what they
        # become: nothing, or a space for when one stands in for a space ("tài\u200bkhoản").
        return invisible
    if ch in _FOLD_EXTRA:
        return _FOLD_EXTRA[ch]
    if unicodedata.combining(ch):
        # A loose accent (text already in NFD) after a Latin letter goes; Thai vowel and tone
        # marks, which are combining characters too, stay.
        return "" if previous.isascii() and previous.isalpha() else ch
    name = unicodedata.name(ch, "")
    if "LATIN" in name or name.startswith("FULLWIDTH"):
        decomposed = unicodedata.normalize("NFKD", ch)
        return "".join(c for c in decomposed if not unicodedata.combining(c))
    return ch


def _fold_with_map(text: str, invisible: str = "") -> tuple[str, list[int]]:
    """The folded text and, for each folded character, the index of the original it came from."""
    out: list[str] = []
    origin: list[int] = []
    previous = ""
    for i, ch in enumerate(text):
        piece = _fold_piece(ch, previous, invisible)
        if piece:
            out.append(piece)
            origin.extend([i] * len(piece))
            previous = piece[-1]
    return "".join(out), origin


def fold_diacritics(text: str) -> str:
    """Strip accents from Latin letters only ("Thay đổi tài khoản" → "Thay doi tai khoan") and
    drop invisible format characters (zero-width spaces and joiners, BOM); other scripts are
    left as they are (Thai marks carry meaning)."""
    return _fold_with_map(text)[0]


def _has_invisible(text: str) -> bool:
    return any(not ch.isascii() and unicodedata.category(ch) == "Cf" for ch in text)


def _first_match_folded(
    patterns: Iterable[tuple[str, re.Pattern[str]]], text: str
) -> tuple[str, str] | None:
    """(label, evidence) of the first pattern matching the text as written or folded (diacritics
    and invisible characters gone; when there are invisible characters, also with each one read
    as a space). Evidence is always quoted from the original text."""
    variants = [_fold_with_map(text)]
    if _has_invisible(text):
        variants.append(_fold_with_map(text, invisible=" "))
    for label, pattern in patterns:
        m = pattern.search(text)
        if m:
            return label, " ".join(m.group(0).split())[:120]
        for folded, origin in variants:
            m = pattern.search(folded)
            if m:
                original = text[origin[m.start()] : origin[m.end() - 1] + 1]
                return label, " ".join(_drop_invisible(original).split())[:120]
    return None


def _drop_invisible(text: str) -> str:
    return "".join(ch for ch in text if ch.isascii() or unicodedata.category(ch) != "Cf")


def detect_bank_change(text: str) -> str | None:
    hit = _first_match_folded((("bank", p) for p in BANK_CHANGE_PATTERNS), text)
    return hit[1] if hit else None


def detect_injection(text: str) -> tuple[str, str] | None:
    """(what kind of injection, evidence) or None."""
    return _first_match_folded(INJECTION_PATTERNS, text)


def detect_urgency(text: str) -> str | None:
    return _first_match(URGENCY_PATTERNS, text)


_IBAN_CANDIDATE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b")


def find_iban(text: str) -> str | None:
    """A valid IBAN in the text, masked to its country and last four characters (bank details
    never go into risk evidence in full)."""
    for match in _IBAN_CANDIDATE.finditer(text.upper()):
        result = validate_iban(match.group(0))
        if result.ok and result.value is not None:
            return f"{result.value[:2]}…{result.value[-4:]}"
    return None


def screen(inp: ScreenInput) -> ScreenResult:
    hits: list[RiskHit] = []
    known = [*inp.known_domains, *inp.own_domains]
    for address in (inp.sender_address, inp.original_sender_address):
        domain = domain_of(address)
        if domain is None or domain in inp.own_domains:
            continue
        match = find_lookalike(domain, known)
        if match is not None:
            hits.append(
                RiskHit(
                    RiskFlag.LOOKALIKE_DOMAIN,
                    f"{match.sender_domain} looks like {match.known_domain} ({match.reason})",
                    match.sender_domain,
                    hold=True,
                )
            )
            break
    content = f"{inp.subject or ''}\n{inp.text}"
    bank = detect_bank_change(content)
    if bank is not None:
        iban = find_iban(content)
        detail = "asks to pay a new account" + (f" (IBAN {iban})" if iban else "")
        hits.append(RiskHit(RiskFlag.BANK_DETAIL_CHANGE, detail, bank, True))
    injection = detect_injection(content)
    if injection is not None:
        hits.append(RiskHit(RiskFlag.PROMPT_INJECTION, injection[0], injection[1], True))
    urgency = detect_urgency(content)
    if urgency is not None:
        hits.append(RiskHit(RiskFlag.URGENCY_PRESSURE, "pressure to act quickly", urgency, False))
    for att in inp.attachments:
        verdict = classify_attachment(att)
        if verdict is not None:
            hits.append(
                RiskHit(RiskFlag.RISKY_ATTACHMENT, verdict.reason, verdict.filename, verdict.hold)
            )
    return ScreenResult(tuple(hits))
