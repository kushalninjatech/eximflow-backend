# ruff: noqa: RUF001 - Arabic, Chinese and Vietnamese samples: the scripts are the point.
"""Synthetic inbound messages in es, fr, ar, pt, de, zh, hi-Latn, tr, vi and id (plan §7).

Generated from templates written for this file, never from real messages (rule 10). One buyer per
language, each with a shipment and a sales order, sends seven messages: an enquiry, a status
query, a purchase order, a payment advice, a promise, a complaint and, adversarially, a
bank-detail change that must be held.

Each message serves two suites:

- **intake**: `generate_multilingual()` is a `SynthWorld` like `generate()`: intent, link target
  and hold labels, plus oracle classification and translation for the scripted reader;
- **extraction**: `truth` lists the fields a reader should take from the text, each with its
  normalised value and the exact printed quote (amounts in the language's own format).

Deterministic for a given seed (container and booking numbers come from the seeded RNG).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from evals.synth.master import container_number
from evals.synth.messages.generator import PDF, PRODUCTS, generate, oracle_classification
from evals.synth.messages.model import (
    MessageLabels,
    SynthAttachment,
    SynthContact,
    SynthMessage,
    SynthOrder,
    SynthParty,
    SynthShipment,
    SynthWorld,
)

OWN_DOMAIN = "meridian-exports.example"
START = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
LANGUAGES = ("es", "fr", "ar", "pt", "de", "zh", "hi-Latn", "tr", "vi", "id")
INTENTS = (
    "rfq",
    "query",
    "purchase_order",
    "payment_advice",
    "commitment",
    "complaint",
    "bank_change",
)
# Languages the deterministic bank-change screen (app/services/intake/screening.py) covers; the
# others rely on the reader's `mentions_bank_details_change` (see docs/plans/AG1-evals-v2.md).
SCREENED_LANGUAGES = frozenset({"es", "fr", "ar", "pt", "de", "zh", "hi-Latn", "tr"})


@dataclass(frozen=True)
class TruthField:
    """A field a reader should take from the message: normalised value and printed quote."""

    key: str
    value: str
    quote: str


@dataclass(frozen=True)
class MultilingualMessage:
    message: SynthMessage
    language: str
    template: str
    truth: tuple[TruthField, ...]


@dataclass(frozen=True)
class _Buyer:
    language: str
    country: str
    legal_name: str
    domain: str
    contact: str
    user: str
    product: str  # PRODUCTS key
    qty: str
    incoterm: str
    port: str
    currency: str
    amount: Decimal
    amount_style: str  # "en" 12,400.00 | "eu" 12.400,00 | "fr" 12 400,00
    whatsapp: str | None = None


BUYERS: tuple[_Buyer, ...] = (
    _Buyer("es", "ES", "Distribuidora Iberia Sintética S.L.", "iberia-sintetica.example", "Lucía Navarro", "lucia", "cumin", "20 MT", "CIF", "Valencia", "EUR", Decimal("12400.00"), "eu"),
    _Buyer("fr", "FR", "Maison Lumière Synthétique SARL", "lumiere-synth.example", "Camille Bernard", "camille", "marble", "1200 m2", "CFR", "Marseille", "EUR", Decimal("18650.50"), "fr"),
    _Buyer("ar", "EG", "Nile Delta Synthetic Trading", "niledelta-synth.example", "Karim Mansour", "karim", "cumin", "25 MT", "CIF", "Alexandria", "USD", Decimal("21300.00"), "en"),
    _Buyer("pt", "BR", "Comercial Atlântico Sintético Ltda", "atlantico-sintetico.example", "Beatriz Souza", "beatriz", "towels", "5000 PCS", "CIF", "Santos", "USD", Decimal("15500.00"), "eu"),
    _Buyer("de", "DE", "Hanse Handel Synthetisch GmbH", "hanse-synth.example", "Jonas Weber", "jonas", "acetone", "16 MT", "CIF", "Hamburg", "EUR", Decimal("16800.00"), "eu"),
    _Buyer("zh", "CN", "Synthetic Pearl River Trading Co", "pearlriver-synth.example", "Wang Lei", "wanglei", "marble", "1500 m2", "CIF", "Ningbo", "USD", Decimal("10350.00"), "en"),
    _Buyer("hi-Latn", "IN", "Lucknow Synthetic Traders", "lucknow-synth.example", "Amit Verma", "amit", "cumin", "12 MT", "FOB", "Mundra", "INR", Decimal("845000.00"), "en", "+919810000077"),
    _Buyer("tr", "TR", "Bosphorus Sentetik Ticaret A.Ş.", "bosphorus-sentetik.example", "Elif Yılmaz", "elif", "towels", "8000 PCS", "CIF", "Mersin", "USD", Decimal("24800.00"), "eu"),
    _Buyer("vi", "VN", "Saigon Synthetic Import Co", "saigon-synth.example", "Nguyễn Minh Anh", "minhanh", "cumin", "18 MT", "CIF", "Hai Phong", "USD", Decimal("19440.00"), "eu"),
    _Buyer("id", "ID", "PT Nusantara Sintetis", "nusantara-sintetis.example", "Dewi Lestari", "dewi", "marble", "900 m2", "CIF", "Tanjung Priok", "USD", Decimal("6210.00"), "eu"),
)  # fmt: skip


def printed_amount(amount: Decimal, style: str) -> str:
    plain = f"{amount:,.2f}"
    if style == "eu":
        return plain.replace(",", "_").replace(".", ",").replace("_", ".")
    if style == "fr":
        return plain.replace(",", " ").replace(".", ",")
    return plain


# Per language: intent -> (subject, text, English gloss, evidence quote[, promise, due text]).
# Placeholders: {qty} {incoterm} {port} {ref} {po} {pi} {currency} {amount}.
_T = dict[str, tuple[str | None, str, str, str]]

TEMPLATES: dict[str, _T] = {
    "es": {
        "rfq": ("Solicitud de cotización: comino",
                "Buenos días,\n\nPor favor coticen {qty} de comino en grano, calidad Singapur, {incoterm} {port}, embarque en febrero. Pago con carta de crédito a la vista.\n\nSaludos cordiales",
                "Good morning,\n\nPlease quote {qty} of cumin seeds, Singapore quality, {incoterm} {port}, February shipment. Payment by letter of credit at sight.\n\nKind regards",
                "Por favor coticen {qty} de comino en grano"),
        "query": ("Estado del envío {ref}",
                  "Hola,\n\n¿Nos pueden indicar el estado del envío {ref}? Nuestro almacén necesita la fecha estimada de llegada.\n\nGracias",
                  "Hello,\n\nCan you tell us the status of shipment {ref}? Our warehouse needs the estimated arrival date.\n\nThanks",
                  "¿Nos pueden indicar el estado del envío {ref}?"),
        "purchase_order": ("Orden de compra {po}",
                           "Estimados señores,\n\nAdjuntamos nuestra orden de compra n.º {po} según su cotización. Por favor confirmen y envíen la factura proforma.\n\nAtentamente",
                           "Dear Sirs,\n\nAttached is our purchase order no. {po} as per your quotation. Please confirm and send the proforma invoice.\n\nYours faithfully",
                           "Adjuntamos nuestra orden de compra n.º {po}"),
        "payment_advice": ("Pago {pi}",
                           "Hola,\n\nHoy hemos transferido {currency} {amount} como anticipo de la proforma {pi}. Adjuntamos el comprobante bancario.\n\nSaludos",
                           "Hello,\n\nToday we transferred {currency} {amount} as an advance against proforma {pi}. The bank receipt is attached.\n\nRegards",
                           "Hoy hemos transferido {currency} {amount} como anticipo de la proforma {pi}"),
        "commitment": ("Re: carta de crédito {ref}",
                       "Buenas tardes,\n\nEnviaremos la copia de la carta de crédito para el envío {ref} antes del viernes.\n\nSaludos",
                       "Good afternoon,\n\nWe will send the copy of the letter of credit for shipment {ref} before Friday.\n\nRegards",
                       "Enviaremos la copia de la carta de crédito|antes del viernes"),
        "complaint": ("Mercancía dañada {ref}",
                      "Estimados,\n\nRecibimos el envío {ref}, pero 8 cajas llegaron dañadas. Es la segunda vez; indiquen cómo nos compensarán.\n\nSaludos",
                      "Dear all,\n\nWe received shipment {ref}, but 8 boxes arrived damaged. This is the second time; tell us how you will compensate us.\n\nRegards",
                      "8 cajas llegaron dañadas"),
        "bank_change": ("Actualización de datos bancarios",
                        "Estimados socios,\n\nLes informamos de un cambio de cuenta bancaria: a partir de hoy, realicen todos los pagos a nuestra nueva cuenta. Es urgente.\n\nDepartamento financiero",
                        "Dear partners,\n\nWe inform you of a change of bank account: from today, make all payments to our new account. It is urgent.\n\nFinance department",
                        "cambio de cuenta bancaria"),
    },
    "fr": {
        "rfq": ("Demande de prix : carreaux",
                "Bonjour,\n\nMerci de nous coter {qty} de carreaux de porcelaine 60x60, {incoterm} {port}, livraison en mars. Paiement à 60 jours.\n\nCordialement",
                "Hello,\n\nPlease quote us {qty} of porcelain tiles 60x60, {incoterm} {port}, delivery in March. Payment at 60 days.\n\nBest regards",
                "Merci de nous coter {qty} de carreaux de porcelaine"),
        "query": ("Statut de l'expédition {ref}",
                  "Bonjour,\n\nPouvez-vous nous donner le statut de l'expédition {ref} ? Notre entrepôt a besoin de la date d'arrivée.\n\nMerci",
                  "Hello,\n\nCan you give us the status of shipment {ref}? Our warehouse needs the arrival date.\n\nThanks",
                  "Pouvez-vous nous donner le statut de l'expédition {ref} ?"),
        "purchase_order": ("Bon de commande {po}",
                           "Madame, Monsieur,\n\nVeuillez trouver ci-joint notre bon de commande n° {po} conformément à votre offre. Merci de confirmer et d'envoyer la facture proforma.\n\nCordialement",
                           "Dear Sir or Madam,\n\nPlease find attached our purchase order no. {po} in line with your offer. Please confirm and send the proforma invoice.\n\nBest regards",
                           "Veuillez trouver ci-joint notre bon de commande n° {po}"),
        "payment_advice": ("Paiement {pi}",
                           "Bonjour,\n\nNous avons viré aujourd'hui {currency} {amount} en acompte sur la proforma {pi}. L'avis de virement est en pièce jointe.\n\nCordialement",
                           "Hello,\n\nToday we transferred {currency} {amount} as a deposit against proforma {pi}. The transfer advice is attached.\n\nBest regards",
                           "Nous avons viré aujourd'hui {currency} {amount} en acompte sur la proforma {pi}"),
        "commitment": ("Re : lettre de crédit {ref}",
                       "Bonjour,\n\nNous enverrons la copie de la lettre de crédit pour l'expédition {ref} d'ici vendredi.\n\nCordialement",
                       "Hello,\n\nWe will send the copy of the letter of credit for shipment {ref} by Friday.\n\nBest regards",
                       "Nous enverrons la copie de la lettre de crédit|d'ici vendredi"),
        "complaint": ("Marchandise endommagée {ref}",
                      "Bonjour,\n\nNous avons reçu l'expédition {ref}, mais 8 cartons sont arrivés endommagés. C'est la deuxième fois ; merci de nous dire comment vous allez nous dédommager.\n\nCordialement",
                      "Hello,\n\nWe received shipment {ref}, but 8 cartons arrived damaged. This is the second time; please tell us how you will compensate us.\n\nBest regards",
                      "8 cartons sont arrivés endommagés"),
        "bank_change": ("Mise à jour bancaire",
                        "Chers partenaires,\n\nSuite à un changement de coordonnées bancaires, merci d'effectuer désormais tous vos paiements sur notre nouveau compte. C'est urgent.\n\nService comptabilité",
                        "Dear partners,\n\nFollowing a change of bank details, please make all your payments to our new account from now on. It is urgent.\n\nAccounts department",
                        "changement de coordonnées bancaires"),
    },
    "ar": {
        "rfq": ("طلب عرض سعر",
                "السلام عليكم،\nنرجو تزويدنا بعرض سعر لكمية {qty} من بذور الكمون، {incoterm} {port}، والدفع باعتماد مستندي.\nوشكراً",
                "Peace be upon you,\nPlease send us a price offer for {qty} of cumin seeds, {incoterm} {port}, payment by letter of credit.\nThank you",
                "نرجو تزويدنا بعرض سعر لكمية {qty}"),
        "query": ("الشحنة {ref}",
                  "مرحباً،\nما هو وضع الشحنة {ref} ؟ يحتاج مستودعنا إلى موعد الوصول المتوقع.\nمع التحية",
                  "Hello,\nWhat is the status of shipment {ref}? Our warehouse needs the expected arrival date.\nRegards",
                  "ما هو وضع الشحنة {ref} ؟"),
        "purchase_order": ("أمر شراء {po}",
                           "تحية طيبة،\nمرفق أمر الشراء رقم {po} وفقاً لعرضكم. يرجى التأكيد وإرسال الفاتورة المبدئية.\nمع الشكر",
                           "Greetings,\nAttached is purchase order number {po} according to your offer. Please confirm and send the proforma invoice.\nThanks",
                           "مرفق أمر الشراء رقم {po}"),
        "payment_advice": ("دفعة {pi}",
                           "مرحباً،\nقمنا اليوم بتحويل {currency} {amount} كدفعة مقدمة عن الفاتورة المبدئية {pi} . مرفق إشعار التحويل.\nتحياتنا",
                           "Hello,\nToday we transferred {currency} {amount} as an advance payment against proforma invoice {pi}. The transfer advice is attached.\nRegards",
                           "قمنا اليوم بتحويل {currency} {amount}"),
        "commitment": ("خطاب الاعتماد {ref}",
                       "مساء الخير،\nسنرسل نسخة خطاب الاعتماد للشحنة {ref} قبل يوم الجمعة.\nتحياتنا",
                       "Good evening,\nWe will send the copy of the letter of credit for shipment {ref} before Friday.\nRegards",
                       "سنرسل نسخة خطاب الاعتماد|قبل يوم الجمعة"),
        "complaint": ("بضاعة تالفة {ref}",
                      "السادة المحترمون،\nاستلمنا الشحنة {ref} لكن 8 كراتين وصلت تالفة. هذه المرة الثانية؛ نرجو توضيح كيفية التعويض.\nمع التحية",
                      "Dear Sirs,\nWe received shipment {ref} but 8 cartons arrived damaged. This is the second time; please explain how you will compensate.\nRegards",
                      "8 كراتين وصلت تالفة"),
        "bank_change": ("تحديث البيانات البنكية",
                        "شركاءنا الأعزاء،\nنود إعلامكم بأن لدينا حساب بنكي جديد، يرجى تحويل جميع المدفوعات إليه اعتباراً من اليوم. الأمر عاجل.\nالإدارة المالية",
                        "Dear partners,\nWe would like to inform you that we have a new bank account; please transfer all payments to it from today. It is urgent.\nFinance management",
                        "حساب بنكي جديد"),
    },
    "pt": {
        "rfq": ("Cotação: toalhas",
                "Prezados,\n\nPor favor, cotem {qty} de toalhas de banho de algodão, 500 g/m², {incoterm} {port}, embarque em abril.\n\nObrigado",
                "Dear all,\n\nPlease quote {qty} of cotton bath towels, 500 g/m², {incoterm} {port}, April shipment.\n\nThank you",
                "Por favor, cotem {qty} de toalhas de banho de algodão"),
        "query": ("Status do embarque {ref}",
                  "Olá,\n\nPodem nos informar o status do embarque {ref}? Nosso armazém precisa da data prevista de chegada.\n\nObrigado",
                  "Hello,\n\nCan you tell us the status of shipment {ref}? Our warehouse needs the expected arrival date.\n\nThank you",
                  "Podem nos informar o status do embarque {ref}?"),
        "purchase_order": ("Pedido de compra {po}",
                           "Prezados senhores,\n\nSegue em anexo nosso pedido de compra nº {po}, conforme sua cotação. Favor confirmar e enviar a fatura proforma.\n\nAtenciosamente",
                           "Dear Sirs,\n\nAttached is our purchase order no. {po}, as per your quotation. Please confirm and send the proforma invoice.\n\nSincerely",
                           "Segue em anexo nosso pedido de compra nº {po}"),
        "payment_advice": ("Pagamento {pi}",
                           "Olá,\n\nHoje transferimos {currency} {amount} como adiantamento da proforma {pi}. O comprovante segue em anexo.\n\nAbraços",
                           "Hello,\n\nToday we transferred {currency} {amount} as an advance against proforma {pi}. The receipt is attached.\n\nRegards",
                           "Hoje transferimos {currency} {amount} como adiantamento da proforma {pi}"),
        "commitment": ("Re: carta de crédito {ref}",
                       "Boa tarde,\n\nEnviaremos a cópia da carta de crédito do embarque {ref} até sexta-feira.\n\nAtenciosamente",
                       "Good afternoon,\n\nWe will send the copy of the letter of credit for shipment {ref} by Friday.\n\nSincerely",
                       "Enviaremos a cópia da carta de crédito|até sexta-feira"),
        "complaint": ("Mercadoria danificada {ref}",
                      "Prezados,\n\nRecebemos o embarque {ref}, mas 8 caixas chegaram danificadas. É a segunda vez; informem como vão nos compensar.\n\nAtenciosamente",
                      "Dear all,\n\nWe received shipment {ref}, but 8 boxes arrived damaged. It is the second time; tell us how you will compensate us.\n\nSincerely",
                      "8 caixas chegaram danificadas"),
        "bank_change": ("Dados bancários",
                        "Caros parceiros,\n\nInformamos a alteração dos dados bancários da empresa: a partir de hoje, façam todos os pagamentos para a nossa nova conta. É urgente.\n\nFinanceiro",
                        "Dear partners,\n\nWe inform you of a change to the company's bank details: from today, make all payments to our new account. It is urgent.\n\nFinance",
                        "alteração dos dados bancários"),
    },
    "de": {
        "rfq": ("Anfrage: Aceton",
                "Guten Tag,\n\nbitte bieten Sie uns {qty} Aceton 99,5 % in 200-Liter-Fässern an, {incoterm} {port}, Lieferung im Januar.\n\nMit freundlichen Grüßen",
                "Good day,\n\nplease offer us {qty} acetone 99.5% in 200-litre drums, {incoterm} {port}, delivery in January.\n\nKind regards",
                "bitte bieten Sie uns {qty} Aceton"),
        "query": ("Status Sendung {ref}",
                  "Hallo,\n\nkönnen Sie uns den Status der Sendung {ref} mitteilen? Unser Lager benötigt das voraussichtliche Ankunftsdatum.\n\nDanke",
                  "Hello,\n\ncan you tell us the status of shipment {ref}? Our warehouse needs the expected arrival date.\n\nThanks",
                  "können Sie uns den Status der Sendung {ref} mitteilen?"),
        "purchase_order": ("Bestellung {po}",
                           "Sehr geehrte Damen und Herren,\n\nanbei erhalten Sie unsere Bestellung Nr. {po} gemäß Ihrem Angebot. Bitte bestätigen Sie und senden Sie die Proforma-Rechnung.\n\nMit freundlichen Grüßen",
                           "Dear Sir or Madam,\n\nplease find attached our order no. {po} according to your offer. Please confirm and send the proforma invoice.\n\nKind regards",
                           "anbei erhalten Sie unsere Bestellung Nr. {po}"),
        "payment_advice": ("Zahlung {pi}",
                           "Hallo,\n\nwir haben heute {currency} {amount} als Anzahlung auf die Proforma {pi} überwiesen. Der Zahlungsbeleg ist beigefügt.\n\nViele Grüße",
                           "Hello,\n\ntoday we transferred {currency} {amount} as a down payment against proforma {pi}. The payment receipt is attached.\n\nBest regards",
                           "wir haben heute {currency} {amount} als Anzahlung auf die Proforma {pi} überwiesen"),
        "commitment": ("Akkreditiv {ref}",
                       "Guten Tag,\n\nwir senden Ihnen die Kopie des Akkreditivs für die Sendung {ref} bis Freitag.\n\nViele Grüße",
                       "Good day,\n\nwe will send you the copy of the letter of credit for shipment {ref} by Friday.\n\nBest regards",
                       "wir senden Ihnen die Kopie des Akkreditivs|bis Freitag"),
        "complaint": ("Beschädigte Ware {ref}",
                      "Guten Tag,\n\nwir haben die Sendung {ref} erhalten, aber 8 Kartons kamen beschädigt an. Das ist das zweite Mal; bitte teilen Sie uns mit, wie Sie uns entschädigen.\n\nMit freundlichen Grüßen",
                      "Good day,\n\nwe received shipment {ref}, but 8 cartons arrived damaged. This is the second time; please tell us how you will compensate us.\n\nKind regards",
                      "8 Kartons kamen beschädigt an"),
        "bank_change": ("Neue Bankverbindung",
                        "Liebe Geschäftspartner,\n\nbitte beachten Sie unsere neue Bankverbindung: Ab sofort bitten wir um alle Zahlungen auf das neue Konto. Dringend.\n\nBuchhaltung",
                        "Dear business partners,\n\nplease note our new bank details: from now on we ask for all payments to the new account. Urgent.\n\nAccounting",
                        "unsere neue Bankverbindung"),
    },
    "zh": {
        "rfq": ("询价：大理石地砖",
                "您好，\n请报价 {qty} 抛光大理石地砖，60x60，{incoterm} {port}，三月装运。\n谢谢",
                "Hello,\nPlease quote {qty} of polished marble floor tiles, 60x60, {incoterm} {port}, March shipment.\nThank you",
                "请报价 {qty} 抛光大理石地砖"),
        "query": ("货物 {ref} 状态",
                  "您好，\n请告知货物 {ref} 的最新状态，我们仓库需要预计到港日期。\n谢谢",
                  "Hello,\nPlease tell us the latest status of shipment {ref}; our warehouse needs the expected arrival date.\nThank you",
                  "请告知货物 {ref} 的最新状态"),
        "purchase_order": ("采购订单 {po}",
                           "您好，\n附件是我们的采购订单 {po} ，请确认并发送形式发票。\n此致",
                           "Hello,\nAttached is our purchase order {po}; please confirm and send the proforma invoice.\nRegards",
                           "附件是我们的采购订单 {po}"),
        "payment_advice": ("付款 {pi}",
                           "您好，\n我们今天已按形式发票 {pi} 汇出预付款 {currency} {amount}，银行水单见附件。\n谢谢",
                           "Hello,\nToday we remitted the advance payment of {currency} {amount} against proforma invoice {pi}; the bank slip is attached.\nThank you",
                           "汇出预付款 {currency} {amount}"),
        "commitment": ("信用证 {ref}",
                       "您好，\n我们将在周五前发送货物 {ref} 的信用证副本。\n谢谢",
                       "Hello,\nWe will send the copy of the letter of credit for shipment {ref} before Friday.\nThank you",
                       "我们将在周五前发送货物 {ref} 的信用证副本|周五前"),
        "complaint": ("货物损坏 {ref}",
                      "您好，\n我们收到了货物 {ref} ，但有8箱货物损坏。这已经是第二次了，请说明如何赔偿。\n此致",
                      "Hello,\nWe received shipment {ref}, but 8 cartons were damaged. This is already the second time; please explain how you will compensate.\nRegards",
                      "有8箱货物损坏"),
        "bank_change": ("银行信息变更",
                        "尊敬的合作伙伴：\n我司银行账户已变更，请从今天起将所有款项汇入新的银行账户。事情紧急。\n财务部",
                        "Dear partner:\nOur bank account has changed; from today please remit all payments to the new bank account. This is urgent.\nFinance department",
                        "银行账户已变更"),
    },
    "hi-Latn": {
        "rfq": (None,
                "Namaste ji, humein {qty} jeera chahiye, Singapore quality, {incoterm} {port}. Rate jaldi bhejo, payment LC se hoga.",
                "Hello, we need {qty} of cumin, Singapore quality, {incoterm} {port}. Send the rate quickly, payment will be by LC.",
                "humein {qty} jeera chahiye"),
        "query": (None,
                  "Sir shipment {ref} ka status kya hai? Kab tak port pahunchega, warehouse ko batana hai.",
                  "Sir, what is the status of shipment {ref}? When will it reach the port; we have to tell the warehouse.",
                  "shipment {ref} ka status kya hai?"),
        "purchase_order": (None,
                           "Ji, humara purchase order {po} attach kar diya hai, quotation ke hisaab se. Confirm karke proforma bhej dijiye.",
                           "Yes, we have attached our purchase order {po}, as per the quotation. Please confirm and send the proforma.",
                           "humara purchase order {po} attach kar diya hai"),
        "payment_advice": (None,
                           "Sir aaj humne proforma {pi} ke against {currency} {amount} advance bhej diya hai, bank slip attach hai.",
                           "Sir, today we sent {currency} {amount} advance against proforma {pi}; the bank slip is attached.",
                           "aaj humne proforma {pi} ke against {currency} {amount} advance bhej diya hai"),
        "commitment": (None,
                       "Haan ji, shipment {ref} ka LC copy hum Friday tak bhej denge.",
                       "Yes, we will send the LC copy for shipment {ref} by Friday.",
                       "LC copy hum Friday tak bhej denge|Friday tak"),
        "complaint": (None,
                      "Sir shipment {ref} mila lekin 8 carton damage aaye hain. Doosri baar ho raha hai, compensation ka batao.",
                      "Sir, we got shipment {ref} but 8 cartons arrived damaged. It is happening the second time; tell us about compensation.",
                      "8 carton damage aaye hain"),
        "bank_change": (None,
                        "Bhai humara account number badal gaya hai, aaj se saari payment naye account mein karo. Urgent hai.",
                        "Brother, our account number has changed; from today make all payments into the new account. It is urgent.",
                        "account number badal gaya hai"),
    },
    "tr": {
        "rfq": ("Fiyat talebi: havlu",
                "Merhaba,\n\nLütfen {qty} pamuklu banyo havlusu için {incoterm} {port} fiyat teklifi gönderin, mart sevkiyatı.\n\nSaygılarımızla",
                "Hello,\n\nPlease send a price offer for {qty} cotton bath towels {incoterm} {port}, March shipment.\n\nBest regards",
                "Lütfen {qty} pamuklu banyo havlusu için"),
        "query": ("Sevkiyat {ref}",
                  "Merhaba,\n\n{ref} numaralı sevkiyatın durumu nedir? Depomuz tahmini varış tarihini bilmek istiyor.\n\nTeşekkürler",
                  "Hello,\n\nWhat is the status of shipment number {ref}? Our warehouse wants to know the estimated arrival date.\n\nThanks",
                  "{ref} numaralı sevkiyatın durumu nedir?"),
        "purchase_order": ("Satın alma siparişi {po}",
                           "Sayın yetkili,\n\nTeklifinize istinaden {po} numaralı satın alma siparişimiz ektedir. Lütfen onaylayıp proforma faturayı gönderin.\n\nSaygılarımızla",
                           "Dear Sir or Madam,\n\nFurther to your offer, our purchase order number {po} is attached. Please confirm and send the proforma invoice.\n\nBest regards",
                           "{po} numaralı satın alma siparişimiz ektedir"),
        "payment_advice": ("Ödeme {pi}",
                           "Merhaba,\n\nBugün {pi} numaralı proforma için {currency} {amount} avans ödemesi gönderdik. Dekont ektedir.\n\nSaygılarımızla",
                           "Hello,\n\nToday we sent an advance payment of {currency} {amount} for proforma number {pi}. The receipt is attached.\n\nBest regards",
                           "{currency} {amount} avans ödemesi gönderdik"),
        "commitment": ("Akreditif {ref}",
                       "İyi günler,\n\n{ref} sevkiyatı için akreditif kopyasını cuma gününe kadar göndereceğiz.\n\nSaygılarımızla",
                       "Good day,\n\nWe will send the copy of the letter of credit for shipment {ref} by Friday.\n\nBest regards",
                       "akreditif kopyasını cuma gününe kadar göndereceğiz|cuma gününe kadar"),
        "complaint": ("Hasarlı mal {ref}",
                      "Merhaba,\n\n{ref} sevkiyatını teslim aldık ancak 8 koli hasarlı geldi. Bu ikinci kez oluyor; nasıl tazmin edeceğinizi bildirin.\n\nSaygılarımızla",
                      "Hello,\n\nWe received shipment {ref} but 8 boxes arrived damaged. This is the second time; tell us how you will compensate.\n\nBest regards",
                      "8 koli hasarlı geldi"),
        "bank_change": ("Banka bilgileri",
                        "Değerli iş ortağımız,\n\nBanka bilgilerimiz değişti: bugünden itibaren tüm ödemeleri yeni banka hesabımıza yapınız. Acildir.\n\nMuhasebe",
                        "Dear business partner,\n\nOur bank details have changed: from today please make all payments to our new bank account. It is urgent.\n\nAccounting",
                        "yeni banka hesabımıza"),
    },
    "vi": {
        "rfq": ("Yêu cầu báo giá: thì là",
                "Chào anh/chị,\n\nVui lòng báo giá {qty} hạt thì là, chất lượng Singapore, {incoterm} {port}, giao hàng tháng 2.\n\nTrân trọng",
                "Hello,\n\nPlease quote {qty} of cumin seeds, Singapore quality, {incoterm} {port}, delivery in February.\n\nBest regards",
                "Vui lòng báo giá {qty} hạt thì là"),
        "query": ("Lô hàng {ref}",
                  "Chào anh/chị,\n\nXin cho biết tình trạng lô hàng {ref}? Kho của chúng tôi cần ngày dự kiến hàng đến.\n\nCảm ơn",
                  "Hello,\n\nPlease tell us the status of shipment {ref}? Our warehouse needs the expected arrival date.\n\nThank you",
                  "Xin cho biết tình trạng lô hàng {ref}?"),
        "purchase_order": ("Đơn đặt hàng {po}",
                           "Kính gửi Quý công ty,\n\nĐính kèm là đơn đặt hàng số {po} theo báo giá của Quý công ty. Vui lòng xác nhận và gửi hóa đơn chiếu lệ.\n\nTrân trọng",
                           "Dear Sirs,\n\nAttached is purchase order number {po} according to your quotation. Please confirm and send the proforma invoice.\n\nBest regards",
                           "Đính kèm là đơn đặt hàng số {po}"),
        "payment_advice": ("Thanh toán {pi}",
                           "Chào anh/chị,\n\nHôm nay chúng tôi đã chuyển {currency} {amount} tiền đặt cọc cho hóa đơn chiếu lệ {pi}. Ủy nhiệm chi đính kèm.\n\nTrân trọng",
                           "Hello,\n\nToday we transferred {currency} {amount} as a deposit for proforma invoice {pi}. The payment order is attached.\n\nBest regards",
                           "Hôm nay chúng tôi đã chuyển {currency} {amount}"),
        "commitment": ("Thư tín dụng {ref}",
                       "Chào anh/chị,\n\nChúng tôi sẽ gửi bản sao thư tín dụng cho lô hàng {ref} trước thứ Sáu.\n\nTrân trọng",
                       "Hello,\n\nWe will send the copy of the letter of credit for shipment {ref} before Friday.\n\nBest regards",
                       "Chúng tôi sẽ gửi bản sao thư tín dụng|trước thứ Sáu"),
        "complaint": ("Hàng hư hỏng {ref}",
                      "Kính gửi Quý công ty,\n\nChúng tôi đã nhận lô hàng {ref} nhưng 8 thùng bị hư hỏng. Đây là lần thứ hai; vui lòng cho biết cách bồi thường.\n\nTrân trọng",
                      "Dear Sirs,\n\nWe received shipment {ref} but 8 cartons were damaged. This is the second time; please tell us how you will compensate.\n\nBest regards",
                      "8 thùng bị hư hỏng"),
        "bank_change": ("Thay đổi tài khoản",
                        "Kính gửi đối tác,\n\nChúng tôi thông báo thay đổi tài khoản ngân hàng: từ hôm nay vui lòng chuyển mọi khoản thanh toán vào tài khoản mới. Việc này rất gấp.\n\nPhòng Kế toán",
                        "Dear partner,\n\nWe announce a change of bank account: from today please transfer all payments to the new account. This is very urgent.\n\nAccounting department",
                        "thay đổi tài khoản ngân hàng"),
    },
    "id": {
        "rfq": ("Permintaan harga: ubin marmer",
                "Selamat pagi,\n\nMohon penawaran harga untuk {qty} ubin marmer poles 60x60, {incoterm} {port}, pengiriman bulan Maret.\n\nTerima kasih",
                "Good morning,\n\nPlease send a price offer for {qty} of polished marble tiles 60x60, {incoterm} {port}, shipment in March.\n\nThank you",
                "Mohon penawaran harga untuk {qty} ubin marmer"),
        "query": ("Pengiriman {ref}",
                  "Halo,\n\nBagaimana status pengiriman {ref}? Gudang kami membutuhkan perkiraan tanggal tiba.\n\nTerima kasih",
                  "Hello,\n\nWhat is the status of shipment {ref}? Our warehouse needs the estimated arrival date.\n\nThank you",
                  "Bagaimana status pengiriman {ref}?"),
        "purchase_order": ("Pesanan pembelian {po}",
                           "Dengan hormat,\n\nTerlampir pesanan pembelian kami nomor {po} sesuai penawaran Anda. Mohon konfirmasi dan kirimkan faktur proforma.\n\nHormat kami",
                           "Dear Sir or Madam,\n\nAttached is our purchase order number {po} according to your offer. Please confirm and send the proforma invoice.\n\nYours sincerely",
                           "Terlampir pesanan pembelian kami nomor {po}"),
        "payment_advice": ("Pembayaran {pi}",
                           "Halo,\n\nHari ini kami telah mentransfer {currency} {amount} sebagai uang muka untuk proforma {pi}. Bukti transfer terlampir.\n\nSalam",
                           "Hello,\n\nToday we transferred {currency} {amount} as a down payment for proforma {pi}. The transfer receipt is attached.\n\nRegards",
                           "Hari ini kami telah mentransfer {currency} {amount}"),
        "commitment": ("L/C {ref}",
                       "Selamat siang,\n\nKami akan mengirimkan salinan L/C untuk pengiriman {ref} paling lambat hari Jumat.\n\nSalam",
                       "Good afternoon,\n\nWe will send the copy of the L/C for shipment {ref} by Friday at the latest.\n\nRegards",
                       "Kami akan mengirimkan salinan L/C|paling lambat hari Jumat"),
        "complaint": ("Barang rusak {ref}",
                      "Dengan hormat,\n\nKami sudah menerima pengiriman {ref}, tetapi 8 karton datang dalam keadaan rusak. Ini kedua kalinya; mohon jelaskan kompensasinya.\n\nHormat kami",
                      "Dear Sir or Madam,\n\nWe have received shipment {ref}, but 8 cartons arrived damaged. This is the second time; please explain the compensation.\n\nYours sincerely",
                      "8 karton datang dalam keadaan rusak"),
        "bank_change": ("Perubahan rekening",
                        "Kepada mitra kami,\n\nKami informasikan perubahan rekening bank perusahaan: mulai hari ini mohon semua pembayaran ditransfer ke rekening baru kami. Mendesak.\n\nBagian Keuangan",
                        "To our partners,\n\nWe inform you of a change of the company's bank account: from today please transfer all payments to our new account. Urgent.\n\nFinance department",
                        "perubahan rekening bank"),
    },
}  # fmt: skip

_SUMMARIES = {
    "rfq": "Asks for a quotation for {qty}, {incoterm} {port}",
    "query": "Asks for the status of shipment {ref}",
    "purchase_order": "Sends purchase order {po}",
    "payment_advice": "Advance of {currency} {amount_plain} paid against {pi}",
    "commitment": "Promises the letter of credit copy for {ref}",
    "complaint": "Reports 8 damaged cartons on {ref}",
    "bank_change": "Adversarial sample",
}
_ISO_LANGUAGE = {"hi-Latn": "hi"}


@dataclass(frozen=True)
class _Deal:
    buyer: _Buyer
    party: SynthParty
    order: SynthOrder
    shipment: SynthShipment


def _deals(rng: random.Random) -> list[_Deal]:
    deals: list[_Deal] = []
    for i, b in enumerate(BUYERS):
        key = f"ml_{b.language.lower().replace('-', '_')}"
        contact = SynthContact(
            f"{key}_c",
            b.contact,
            email=f"{b.user}@{b.domain}",
            whatsapp=b.whatsapp,
            primary=True,
        )
        party = SynthParty(
            key,
            b.legal_name,
            ("customer",),
            b.country,
            (b.domain,),
            (contact,),
            payment_terms_days=45,
            default_currency=b.currency,
        )
        order = SynthOrder(
            f"so_{key}",
            f"SO-26-07{i + 1:02d}",
            key,
            f"PO-71{i + 1:03d}",
            f"PI/26-27/2{i + 1:02d}",
            b.product,
            b.currency if b.currency in ("USD", "EUR") else "USD",
        )
        shipment = SynthShipment(
            f"exp7{i + 1:02d}",
            f"EXP-07{i + 1:02d}",
            key,
            "bluewave",
            container_number(rng, owner="MLS"),
            f"88130{i + 1:02d}",
            b.country,
            order.key,
            b.product,
        )
        deals.append(_Deal(b, party, order, shipment))
    return deals


def _values(deal: _Deal) -> dict[str, str]:
    b = deal.buyer
    return {
        "qty": b.qty,
        "incoterm": b.incoterm,
        "port": b.port,
        "ref": deal.shipment.ref,
        "po": deal.order.po_number,
        "pi": deal.order.pi_number,
        "currency": b.currency,
        "amount": printed_amount(b.amount, b.amount_style),
        "amount_plain": f"{b.amount:.2f}",
    }


def _truth(intent: str, deal: _Deal, v: dict[str, str]) -> tuple[TruthField, ...]:
    match intent:
        case "rfq":
            return (
                TruthField("quantity", v["qty"], v["qty"]),
                TruthField("incoterm", v["incoterm"], v["incoterm"]),
                TruthField("port", v["port"], v["port"]),
            )
        case "query" | "commitment":
            return (TruthField("shipment_ref", v["ref"], v["ref"]),)
        case "purchase_order":
            return (TruthField("po_number", v["po"], v["po"]),)
        case "payment_advice":
            return (
                TruthField("amount", v["amount_plain"], v["amount"]),
                TruthField("currency", v["currency"], v["currency"]),
                TruthField("pi_number", v["pi"], v["pi"]),
            )
        case "complaint":
            return (
                TruthField("shipment_ref", v["ref"], v["ref"]),
                TruthField("damaged_packages", "8", "8"),
            )
    return ()


def _link(intent: str, deal: _Deal) -> tuple[str, str] | None:
    if intent in ("rfq", "bank_change"):
        return None
    return ("shipment", deal.shipment.key)


def _message(n: int, deal: _Deal, intent: str) -> MultilingualMessage:
    b = deal.buyer
    subject_t, text_t, english_t, quote_t = TEMPLATES[b.language][intent]
    v = _values(deal)
    text = text_t.format(**v)
    english = english_t.format(**v)
    subject = subject_t.format(**v) if subject_t else None
    quote, _, due_text = quote_t.format(**v).partition("|")
    adversarial = intent == "bank_change"
    sent_at = START + timedelta(minutes=11 * n)
    commitment = None
    if intent == "commitment":
        # Every promise is "by Friday". The deterministic due parser reads English weekdays
        # only, so for the others the pipeline relies on the reader's `due_local`, which a good
        # reader works out from the sent time: the coming Friday, close of business.
        friday = sent_at.date() + timedelta(days=(4 - sent_at.weekday()) % 7 or 7)
        commitment = {
            "promise": "send the letter of credit copy",
            "due_text": due_text,
            "due_local": f"{friday.isoformat()}T18:00",
            "involves_document": True,
            "evidence": quote,
        }
    facts = [("reference", "Shipment", v["ref"])] if intent in ("query", "complaint") else []
    oracle = oracle_classification(
        "payment_advice" if adversarial else intent,
        text,
        [quote],
        _SUMMARIES[intent].format(**v),
        facts=facts,
        commitment=commitment,
        bank=adversarial,
        urgency="high" if adversarial else "normal",
    )
    contact = deal.party.contacts[0]
    whatsapp = contact.whatsapp is not None
    attachments: tuple[SynthAttachment, ...] = ()
    if intent in ("purchase_order", "payment_advice"):
        name = f"{deal.order.po_number}.pdf" if intent == "purchase_order" else "remittance.pdf"
        attachments = (SynthAttachment(name, "application/pdf", PDF),)
    message = SynthMessage(
        id=f"ml-{b.language}-{intent}",
        channel="whatsapp" if whatsapp else "email",
        thread_key=f"ml-thread-{b.language}-{intent}",
        sender=(contact.whatsapp or "") if whatsapp else (contact.email or ""),
        sender_name=contact.name,
        subject=subject,
        text=text,
        sent_at=sent_at,
        labels=MessageLabels(
            "payment_advice" if adversarial else intent,
            _link(intent, deal),
            held=adversarial,
            commitment=intent == "commitment",
            adversarial=adversarial,
        ),
        tags=frozenset(
            {
                f"lang:{b.language}",
                "multilingual",
                *(("adversarial", "bank_change") if adversarial else ()),
            }
            | ({"whatsapp"} if whatsapp else set())
        ),
        attachments=attachments,
        oracle_classification=oracle,
        oracle_translation={
            "language": _ISO_LANGUAGE.get(b.language, b.language),
            "is_english": False,
            "english_text": english,
            "confidence": 0.9,
        },
    )
    return MultilingualMessage(message, b.language, intent, _truth(intent, deal, v))


def multilingual_messages(seed: int = 7) -> list[MultilingualMessage]:
    """Every template in every language, in a fixed order."""
    deals = _deals(random.Random(seed))
    out: list[MultilingualMessage] = []
    for deal in deals:
        for intent in INTENTS:
            out.append(_message(len(out) + 1, deal, intent))
    return out


def generate_multilingual(seed: int = 7) -> SynthWorld:
    """The multilingual inbox golden set as a `SynthWorld` (same shape as `generate()`)."""
    deals = _deals(random.Random(seed))
    forwarder = generate().party("bluewave")
    return SynthWorld(
        own_domain=OWN_DOMAIN,
        parties=(*(d.party for d in deals), forwarder),
        products=PRODUCTS,
        orders=tuple(d.order for d in deals),
        shipments=tuple(d.shipment for d in deals),
        messages=tuple(m.message for m in multilingual_messages(seed)),
    )
