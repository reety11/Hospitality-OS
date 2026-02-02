from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

LINE_CATEGORY_PREDICTOR = "deterministic"
LINE_CATEGORY_PREDICTOR_VERSION = "v1"
FALLBACK_CATEGORY_ID = "other"
FALLBACK_CONFIDENCE = 0.2


@dataclass(frozen=True)
class CategoryDefinition:
    category_id: str
    label: str
    description: str


@dataclass(frozen=True)
class CategoryRule:
    category_id: str
    supplier_keywords: tuple[str, ...] = ()
    line_keywords: tuple[str, ...] = ()
    supplier_confidence: float = 0.0
    line_confidence: float = 0.0
    both_confidence: float = 0.0


@dataclass(frozen=True)
class LineCategoryPrediction:
    category_id: str
    confidence: float
    reason_codes: tuple[str, ...]
    predictor: str
    predictor_version: str


OVERHEAD_TAXONOMY: tuple[CategoryDefinition, ...] = (
    CategoryDefinition(
        category_id="food",
        label="Food",
        description="Food ingredients and produce for service.",
    ),
    CategoryDefinition(
        category_id="beverage",
        label="Beverage",
        description="Non-alcoholic beverage inventory and soft drinks.",
    ),
    CategoryDefinition(
        category_id="alcohol",
        label="Alcohol",
        description="Alcoholic beverage inventory including beer, wine, and spirits.",
    ),
    CategoryDefinition(
        category_id="packaging",
        label="Packaging",
        description="Takeaway packaging, containers, cups, and disposables.",
    ),
    CategoryDefinition(
        category_id="utilities",
        label="Utilities",
        description="Electricity, gas, water, and other utilities.",
    ),
    CategoryDefinition(
        category_id="rent",
        label="Rent",
        description="Property rent, lease payments, and service charge.",
    ),
    CategoryDefinition(
        category_id="rates",
        label="Business Rates",
        description="Business or council rates for the site.",
    ),
    CategoryDefinition(
        category_id="insurance",
        label="Insurance",
        description="Insurance premiums and liability cover.",
    ),
    CategoryDefinition(
        category_id="repairs_maintenance",
        label="Repairs & Maintenance",
        description="Repairs, servicing, and maintenance work.",
    ),
    CategoryDefinition(
        category_id="cleaning",
        label="Cleaning",
        description="Cleaning supplies, hygiene, and janitorial services.",
    ),
    CategoryDefinition(
        category_id="laundry",
        label="Laundry & Linen",
        description="Laundry services, linen hire, and uniforms.",
    ),
    CategoryDefinition(
        category_id="waste",
        label="Waste",
        description="Waste removal, recycling, and refuse services.",
    ),
    CategoryDefinition(
        category_id="pest_control",
        label="Pest Control",
        description="Pest control visits and pest prevention supplies.",
    ),
    CategoryDefinition(
        category_id="marketing",
        label="Marketing",
        description="Advertising, promotions, and brand marketing costs.",
    ),
    CategoryDefinition(
        category_id="subscriptions",
        label="Subscriptions & Software",
        description="Software subscriptions, POS fees, and SaaS services.",
    ),
    CategoryDefinition(
        category_id="professional_fees",
        label="Professional Fees",
        description="Accounting, legal, consulting, and advisory services.",
    ),
    CategoryDefinition(
        category_id="telecoms",
        label="Telecoms",
        description="Phone, internet, and telecoms services.",
    ),
    CategoryDefinition(
        category_id="bank_fees",
        label="Bank & Merchant Fees",
        description="Bank charges and card processing fees.",
    ),
    CategoryDefinition(
        category_id="security",
        label="Security",
        description="Security services, alarms, and CCTV.",
    ),
    CategoryDefinition(
        category_id="equipment",
        label="Equipment",
        description="Kitchen or operational equipment purchases.",
    ),
    CategoryDefinition(
        category_id="office_supplies",
        label="Office Supplies",
        description="Stationery, office supplies, and printing.",
    ),
    CategoryDefinition(
        category_id="transport",
        label="Transport & Delivery",
        description="Courier, delivery, and transport-related spend.",
    ),
    CategoryDefinition(
        category_id="other",
        label="Other",
        description="Unmapped or miscellaneous overhead spend.",
    ),
)


DEFAULT_CATEGORY_RULES: tuple[CategoryRule, ...] = (
    CategoryRule(
        category_id="food",
        supplier_keywords=(
            "bidfood",
            "brakes",
            "sysco",
            "booker",
            "macro",
            "bestway",
            "wholesale",
            "butcher",
            "greencore",
            "produce",
        ),
        line_keywords=(
            "meat",
            "beef",
            "chicken",
            "fish",
            "seafood",
            "veg",
            "vegetable",
            "fruit",
            "dairy",
            "milk",
            "cheese",
            "bread",
            "flour",
            "ingredients",
            "produce",
            "bakery",
            "rice",
            "pasta",
        ),
        supplier_confidence=0.75,
        line_confidence=0.72,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="beverage",
        supplier_keywords=(
            "britvic",
            "coca cola",
            "pepsi",
            "fever tree",
            "schweppes",
            "innocent",
        ),
        line_keywords=(
            "cola",
            "coke",
            "soda",
            "soft drink",
            "juice",
            "water",
            "tonic",
            "lemonade",
        ),
        supplier_confidence=0.78,
        line_confidence=0.7,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="alcohol",
        supplier_keywords=(
            "diageo",
            "heineken",
            "carlsberg",
            "molson",
            "pernod",
            "bacardi",
            "ab inbev",
        ),
        line_keywords=(
            "beer",
            "lager",
            "cider",
            "wine",
            "vodka",
            "gin",
            "whisky",
            "whiskey",
            "rum",
            "spirits",
            "keg",
            "ale",
        ),
        supplier_confidence=0.8,
        line_confidence=0.72,
        both_confidence=0.92,
    ),
    CategoryRule(
        category_id="packaging",
        supplier_keywords=("packaging", "disposables"),
        line_keywords=(
            "packaging",
            "box",
            "boxes",
            "bag",
            "bags",
            "container",
            "containers",
            "takeaway",
            "disposable",
            "cup",
            "cups",
            "lid",
            "lids",
        ),
        supplier_confidence=0.65,
        line_confidence=0.7,
        both_confidence=0.85,
    ),
    CategoryRule(
        category_id="utilities",
        supplier_keywords=(
            "edf",
            "eon",
            "british gas",
            "octopus",
            "npower",
            "utility",
            "utilities",
            "thames water",
            "severn trent",
        ),
        line_keywords=(
            "electric",
            "electricity",
            "gas",
            "water",
            "energy",
            "utility",
            "wastewater",
            "sewer",
        ),
        supplier_confidence=0.8,
        line_confidence=0.85,
        both_confidence=0.95,
    ),
    CategoryRule(
        category_id="rent",
        supplier_keywords=("landlord", "estate", "property", "realty", "leasing"),
        line_keywords=("rent", "lease", "service charge"),
        supplier_confidence=0.8,
        line_confidence=0.9,
        both_confidence=0.95,
    ),
    CategoryRule(
        category_id="rates",
        supplier_keywords=("council", "rate"),
        line_keywords=("business rates", "council rates", "rates"),
        supplier_confidence=0.75,
        line_confidence=0.85,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="insurance",
        supplier_keywords=("insurance", "broker"),
        line_keywords=("insurance", "premium", "policy", "liability"),
        supplier_confidence=0.8,
        line_confidence=0.85,
        both_confidence=0.92,
    ),
    CategoryRule(
        category_id="repairs_maintenance",
        supplier_keywords=("maintenance", "engineer", "repair"),
        line_keywords=(
            "repair",
            "repairs",
            "maintenance",
            "service call",
            "call out",
            "engineer",
            "parts",
            "servicing",
        ),
        supplier_confidence=0.7,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="cleaning",
        supplier_keywords=("clean", "hygiene", "janitorial"),
        line_keywords=(
            "cleaning",
            "cleaner",
            "detergent",
            "sanitiser",
            "sanitizer",
            "hygiene",
            "soap",
            "bleach",
        ),
        supplier_confidence=0.7,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="laundry",
        supplier_keywords=("laundry", "linen"),
        line_keywords=("laundry", "linen", "towel", "napkin", "tablecloth", "workwear"),
        supplier_confidence=0.7,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="waste",
        supplier_keywords=("biffa", "veolia", "waste", "recycling"),
        line_keywords=("waste", "recycling", "refuse", "skip", "bin"),
        supplier_confidence=0.75,
        line_confidence=0.8,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="pest_control",
        supplier_keywords=("pest", "hygiene"),
        line_keywords=("pest", "rodent", "insect", "fumigation"),
        supplier_confidence=0.75,
        line_confidence=0.8,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="marketing",
        supplier_keywords=("facebook", "google", "meta", "instagram", "tiktok", "mailchimp"),
        line_keywords=(
            "advert",
            "advertising",
            "marketing",
            "promo",
            "promotion",
            "printing",
            "signage",
            "design",
            "branding",
        ),
        supplier_confidence=0.75,
        line_confidence=0.75,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="subscriptions",
        supplier_keywords=(
            "squareup",
            "toast",
            "lightspeed",
            "xero",
            "sage",
            "subscription",
        ),
        line_keywords=(
            "subscription",
            "license",
            "software",
            "saas",
            "pos",
            "monthly fee",
        ),
        supplier_confidence=0.75,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="professional_fees",
        supplier_keywords=("accountant", "legal", "consulting"),
        line_keywords=(
            "accountant",
            "accountancy",
            "legal",
            "solicitor",
            "consulting",
            "consultant",
            "bookkeeping",
            "payroll",
        ),
        supplier_confidence=0.75,
        line_confidence=0.8,
        both_confidence=0.9,
    ),
    CategoryRule(
        category_id="telecoms",
        supplier_keywords=("bt", "vodafone", "o2", "ee", "sky"),
        line_keywords=("broadband", "internet", "phone", "telecom", "mobile"),
        supplier_confidence=0.75,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="bank_fees",
        supplier_keywords=("stripe", "paypal", "sumup", "worldpay", "square"),
        line_keywords=(
            "merchant fee",
            "card processing",
            "transaction fee",
            "bank fee",
            "service fee",
        ),
        supplier_confidence=0.75,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="security",
        supplier_keywords=("security", "alarm"),
        line_keywords=("security", "alarm", "cctv", "guard", "monitoring"),
        supplier_confidence=0.75,
        line_confidence=0.75,
        both_confidence=0.88,
    ),
    CategoryRule(
        category_id="equipment",
        supplier_keywords=("equipment", "catering"),
        line_keywords=(
            "equipment",
            "fridge",
            "freezer",
            "oven",
            "dishwasher",
            "range",
            "extractor",
            "kitchen equipment",
            "microwave",
        ),
        supplier_confidence=0.65,
        line_confidence=0.7,
        both_confidence=0.85,
    ),
    CategoryRule(
        category_id="office_supplies",
        supplier_keywords=("stationery", "office"),
        line_keywords=("stationery", "paper", "office", "printer", "ink", "pen", "pens"),
        supplier_confidence=0.65,
        line_confidence=0.7,
        both_confidence=0.85,
    ),
    CategoryRule(
        category_id="transport",
        supplier_keywords=("courier", "logistics", "fuel"),
        line_keywords=(
            "delivery",
            "courier",
            "freight",
            "fuel",
            "diesel",
            "petrol",
            "transport",
        ),
        supplier_confidence=0.65,
        line_confidence=0.7,
        both_confidence=0.85,
    ),
)


class DeterministicLineCategorizer:
    def __init__(
        self,
        rules: Iterable[CategoryRule] | None = None,
        *,
        fallback_category_id: str = FALLBACK_CATEGORY_ID,
        fallback_confidence: float = FALLBACK_CONFIDENCE,
    ) -> None:
        self._rules = tuple(rules) if rules is not None else DEFAULT_CATEGORY_RULES
        self._fallback_category_id = fallback_category_id
        self._fallback_confidence = fallback_confidence

    @property
    def predictor(self) -> str:
        return LINE_CATEGORY_PREDICTOR

    @property
    def predictor_version(self) -> str:
        return LINE_CATEGORY_PREDICTOR_VERSION

    def predict_line(
        self,
        *,
        supplier_key: str | None,
        line_description: str | None,
    ) -> LineCategoryPrediction:
        supplier_text = _normalize_text(supplier_key)
        line_text = _normalize_text(line_description)

        best = None
        for rule in self._rules:
            candidate = _evaluate_rule(rule, supplier_text, line_text)
            if candidate is None:
                continue
            if best is None:
                best = candidate
                continue
            if candidate.confidence > best.confidence:
                best = candidate
                continue
            if candidate.confidence == best.confidence and (
                len(candidate.reason_codes) > len(best.reason_codes)
            ):
                best = candidate

        if best is None:
            return LineCategoryPrediction(
                category_id=self._fallback_category_id,
                confidence=self._fallback_confidence,
                reason_codes=("no_rule_match",),
                predictor=self.predictor,
                predictor_version=self.predictor_version,
            )
        return LineCategoryPrediction(
            category_id=best.category_id,
            confidence=best.confidence,
            reason_codes=best.reason_codes,
            predictor=self.predictor,
            predictor_version=self.predictor_version,
        )


@dataclass(frozen=True)
class _Candidate:
    category_id: str
    confidence: float
    reason_codes: tuple[str, ...]


def _evaluate_rule(
    rule: CategoryRule,
    supplier_text: str,
    line_text: str,
) -> _Candidate | None:
    supplier_matches = _match_keywords(supplier_text, rule.supplier_keywords)
    line_matches = _match_keywords(line_text, rule.line_keywords)
    if not supplier_matches and not line_matches:
        return None

    confidence = 0.0
    if supplier_matches:
        confidence = max(confidence, rule.supplier_confidence)
    if line_matches:
        confidence = max(confidence, rule.line_confidence)
    if supplier_matches and line_matches:
        confidence = max(confidence, rule.both_confidence)

    reason_codes: list[str] = [f"category:{rule.category_id}"]
    if supplier_matches and line_matches:
        reason_codes.append("match:both")
    elif supplier_matches:
        reason_codes.append("match:supplier")
    elif line_matches:
        reason_codes.append("match:line")
    reason_codes.extend(f"supplier_keyword:{match}" for match in supplier_matches)
    reason_codes.extend(f"line_keyword:{match}" for match in line_matches)

    return _Candidate(
        category_id=rule.category_id,
        confidence=max(0.0, min(1.0, confidence)),
        reason_codes=tuple(reason_codes),
    )


def _normalize_text(text: str | None) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _match_keywords(text: str, keywords: Iterable[str]) -> tuple[str, ...]:
    if not text:
        return ()
    padded = f" {text} "
    matches = [keyword for keyword in keywords if f" {keyword} " in padded]
    return tuple(matches)


__all__ = [
    "CategoryDefinition",
    "CategoryRule",
    "DEFAULT_CATEGORY_RULES",
    "DeterministicLineCategorizer",
    "FALLBACK_CATEGORY_ID",
    "FALLBACK_CONFIDENCE",
    "LINE_CATEGORY_PREDICTOR",
    "LINE_CATEGORY_PREDICTOR_VERSION",
    "LineCategoryPrediction",
    "OVERHEAD_TAXONOMY",
]
