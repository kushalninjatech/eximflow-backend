"""Brazil: CNPJ (numeric and alphanumeric), CPF, and the Siscomex habilitação (RADAR) modality.

CNPJ (Cadastro Nacional da Pessoa Jurídica), Receita Federal, "Novo CNPJ alfanumérico: perguntas
e respostas", questions 2, 7, 14 and 21
(https://www.gov.br/receitafederal/pt-br/centrais-de-conteudo/publicacoes/perguntas-e-respostas/cnpj/cnpj-alfanumerico.pdf,
read 2026-12-03), and Serpro, "Cálculo dos dígitos verificadores de CNPJ alfanumérico"
(https://serpro.gov.br/menu/noticias/videos/calculodvcnpjalfanaumerico.pdf, read 2026-12-03):

- 14 positions `AA.AAA.AAA/AAAA-DV`: positions 1-12 are digits 0-9 or upper-case letters A-Z, the
  last two are numeric check digits. Numeric CNPJs stay valid and both formats coexist (from July
  2026, IN RFB 2.119/2022 as amended by IN RFB 2.229/2024).
- Check digits by modulus 11: each character's value is its ASCII code minus 48 (A = 17 ... Z =
  42; digits keep their value, so the rule is the numeric CNPJ's). Weights 2 to 9 from the right,
  restarting after the eighth character; a remainder of 0 or 1 gives 0, else 11 - remainder. The
  second digit repeats this over the 12 characters plus the first digit. Worked example:
  12.ABC.345/01DE -> 35.

CPF (Cadastro de Pessoas Físicas): 11 digits, two check digits by modulus 11 (weights 10..2, then
11..2). Receita Federal states the 11 digits and that the ninth is the fiscal region
(https://www.gov.br/receitafederal/pt-br/assuntos/educacao-fiscal/educacao_fiscal/folhetos-orientativos/cadastros-dig.pdf,
read 2026-12-03) but no Receita page with the check-digit algorithm was found, so a mismatch is a warning
(`ChecksumStatus.UNOFFICIAL`).
TODO(verify): a Receita Federal publication of the CPF check-digit algorithm (then VERIFIED).

Numbers whose characters are all the same (000.000.000-00, 111.111.111-11, 00.000.000/0000-00)
pass modulus 11 but get a warning (the id stays usable). The federal validation rules of SIPREV
(Dataprev, Ministério da Previdência;
https://www.gov.br/previdencia/pt-br/outros/imagens/2015/07/rgrva_RegrasValidacao.pdf, RV_01 and
RV_02, read 2026-12-03) say "Recusar todos os dígitos iguais", but that is a pension system's rule,
not Receita Federal's, so it does not block.
TODO(verify): a Receita Federal source that it never issues a CPF or CNPJ of one repeated digit
(then refuse them).
"""

from __future__ import annotations

import re
from typing import Final

from app.packs.base import ChecksumStatus, check_tax_id
from app.validators.codes import ValidationCode
from app.validators.result import Result, passed, warning

CNPJ_RE: Final = re.compile(r"[0-9A-Z]{12}\d{2}")
CPF_RE: Final = re.compile(r"\d{11}")

CNPJ_HINT: Final = "14 characters: 12 letters or digits and 2 check digits, like 12.ABC.345/01DE-35"
CPF_HINT: Final = "11 digits, like 123.456.789-09"
CNPJ_REPEATED_HINT: Final = "all 14 characters are the same; please re-check the number"
CPF_REPEATED_HINT: Final = "all 11 digits are the same; please re-check the number"


def _value(char: str) -> int:
    """Receita's character value: ASCII code minus 48 (0-9 -> 0-9, A-Z -> 17-42)."""
    return ord(char) - 48


def _mod11_digit(total: int) -> int:
    remainder = total % 11
    return 0 if remainder < 2 else 11 - remainder


def cnpj_check_digits(first12: str) -> str:
    """The two check digits of a CNPJ (numeric or alphanumeric) from its first 12 characters."""
    body = first12.upper()
    if not CNPJ_RE.fullmatch(body + "00"):
        raise ValueError("a CNPJ body is 12 digits or upper-case letters")
    digits = ""
    for _ in range(2):
        chars = body + digits
        # Weights 2..9 from the right, restarting after the eighth character.
        total = sum(_value(c) * (2 + i % 8) for i, c in enumerate(reversed(chars)))
        digits += str(_mod11_digit(total))
    return digits


def cpf_check_digits(first9: str) -> str:
    """The two check digits of a CPF from its first 9 digits (weights 10..2, then 11..2)."""
    if not re.fullmatch(r"\d{9}", first9):
        raise ValueError("a CPF body is 9 digits")
    digits = ""
    for _ in range(2):
        chars = first9 + digits
        total = sum(int(c) * (len(chars) + 1 - i) for i, c in enumerate(chars))
        digits += str(_mod11_digit(total))
    return digits


def _warn_if_repeated(result: Result[str], *, name: str, hint: str) -> Result[str]:
    """Add a warning when every character is the same (not a Receita rule, so never an error)."""
    value = result.value
    if not result.ok or value is None or len(set(value)) != 1:
        return result
    return passed(
        value, *result.warnings, warning(ValidationCode.TAX_ID_FORMAT, name=name, hint=hint)
    )


def validate_cnpj(raw: str) -> Result[str]:
    """CNPJ, numeric or alphanumeric: punctuation removed, upper-cased, Receita's modulus 11.

    One repeated character (00.000.000/0000-00) passes modulus 11 and only warns.
    """
    result = check_tax_id(
        raw,
        name="CNPJ",
        hint=CNPJ_HINT,
        pattern=CNPJ_RE,
        checksum=lambda v: cnpj_check_digits(v[:12]) == v[12:],
        checksum_status=ChecksumStatus.VERIFIED,
    )
    return _warn_if_repeated(result, name="CNPJ", hint=CNPJ_REPEATED_HINT)


def validate_cpf(raw: str) -> Result[str]:
    """CPF: 11 digits; a check-digit mismatch or one repeated digit warns (both unofficial)."""
    result = check_tax_id(
        raw,
        name="CPF",
        hint=CPF_HINT,
        pattern=CPF_RE,
        checksum=lambda v: cpf_check_digits(v[:9]) == v[9:],
        checksum_status=ChecksumStatus.UNOFFICIAL,
    )
    return _warn_if_repeated(result, name="CPF", hint=CPF_REPEATED_HINT)


# Siscomex habilitação modalities of a goods declarant (IN RFB 1.984/2020 art. 16; the Limitada
# limits are art. 17; twelve months without operations disables it, art. 47). Read 2026-12-03 on
# a consolidated copy (https://www.normasbrasil.com.br/norma/instrucao-normativa-1984-2020_403421.html);
# IN RFB 2.292/2025 amends the IN but not arts. 16, 17 or 47.
# TODO(verify): the RADAR modalities, the USD 50,000 / 150,000 six-month limits and the 12-month
# inactivity rule on the Receita Federal's own text of IN RFB 1.984/2020.
RADAR_MODALITIES: Final = ("EXPRESSA", "LIMITADA", "ILIMITADA")
RADAR_RE: Final = re.compile("|".join(RADAR_MODALITIES))
RADAR_HINT: Final = (
    "the modality: Expressa (listed companies, their wholly owned subsidiaries and state-owned "
    "companies; no limit), Limitada (imports up to USD 50,000 or USD 150,000 per six months, "
    "by estimated financial capacity) or Ilimitada (no limit)"
)


def validate_radar(raw: str) -> Result[str]:
    """The company's habilitação modality; RADAR is keyed to the CNPJ, so it has no number."""
    return check_tax_id(
        raw, name="Habilitação no Siscomex (RADAR)", hint=RADAR_HINT, pattern=RADAR_RE
    )
