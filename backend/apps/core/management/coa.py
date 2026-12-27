"""Standard 4-level chart of accounts (IFRS / Egyptian Accounting Standards presentation), bilingual.
Level 1 = class, 2 = group, 3 = sub-group, 4 = postable ledger account.
Node: (code, name_en, name_ar, type, children-or-flags...). Root nodes also carry the account class.
"""

C = "control"
IC = "intercompany"


def CF(category):
    """Flag: explicit cash-flow-statement classification override for this leaf account (stored on
    Account.cash_flow_category; see apps.ledger.reports.CF_DEFAULT/cash_flow()). Only needed where the
    account_type's generic default would misclassify the account -- e.g. short-term borrowings are
    `current_liability`, whose only default is the generic operating fallback, even though drawing
    down or repaying a borrowing is a financing activity, not an operating one."""
    return f"cf:{category}"

CHART = [
    ("1", "Assets", "الأصول", "group", "asset", [
        ("11", "Current Assets", "الأصول المتداولة", "group", [
            ("1101", "Cash and Cash Equivalents", "النقدية وما في حكمها", "group", [
                ("110101", "Main Cash Box", "الخزينة الرئيسية", "cash"),
                ("110102", "Petty Cash", "العهدة النقدية (المصروفات النثرية)", "cash"),
                ("110110", "Bank — Main Operating Account", "البنك — الحساب الجاري الرئيسي", "bank"),
                ("110111", "Bank — Foreign Currency Account", "البنك — حساب العملات الأجنبية", "bank"),
            ]),
            ("1102", "Trade and Other Receivables", "العملاء والمدينون", "group", [
                ("110201", "Accounts Receivable — Trade", "العملاء", "receivable", C),
                ("110202", "Allowance for Expected Credit Losses", "مخصص خسائر ائتمانية متوقعة", "current_asset"),
                ("110203", "Employee Advances", "سلف العاملين", "current_asset"),
                ("110204", "Other Receivables", "مدينون متنوعون", "current_asset"),
                ("110205", "Notes Receivable — Cheques Under Collection", "أوراق القبض — شيكات تحت التحصيل",
                 "notes_receivable", C),
                ("110206", "Taxes Withheld by Customers", "ضرائب خصم من المنبع لدى العملاء (خصم وإضافة)",
                 "wht_receivable", C),
                ("110207", "Due from Related Companies", "مستحق من شركات ذات علاقة", "current_asset", IC),
                ("110208", "Shareholders' Current Account — Debit Balance", "جاري المساهمين — مدين", "current_asset"),
            ]),
            ("1103", "Inventories", "المخزون", "group", [
                ("110301", "Inventory — Finished Goods / Merchandise", "مخزون البضاعة التامة / بضاعة بغرض البيع",
                 "inventory", C),
                ("110302", "Inventory — Raw Materials", "مخزون الخامات", "inventory", C),
                ("110303", "Goods in Transit", "بضاعة بالطريق", "inventory"),
                ("110304", "Work in Progress", "إنتاج تحت التشغيل", "wip", C),
                # FC screen-review item #2 (2026-12-13): a separate stage for an intermediate
                # product consumed by a later manufacturing order, distinct from 110301 (ready to
                # sell) and 110304 (still mid-production in one order). Assign a "Semi-Finished
                # Goods" product category to this account (see setup_company.py) -- no other
                # wiring needed, since inventory/manufacturing already resolve the GL account
                # purely from the product's own category.
                ("110305", "Inventory — Semi-Finished Goods", "مخزون منتج نصف مصنع", "inventory", C),
                # FC screen-review item #1 (2026-12-13): our own stock physically held at a
                # partner's premises on consignment-out (see inventory.models.Warehouse,
                # inventory.services.transfer) -- separated here from 110301 so it no longer looks
                # like ordinary on-hand stock on the balance sheet.
                ("110306", "Inventory — Held on Consignment (Out)", "مخزون لدى الغير بالأمانة", "inventory", C),
            ]),
            ("1104", "Prepayments and Tax Assets", "مصروفات مدفوعة مقدماً وأرصدة ضريبية", "group", [
                ("110401", "Prepaid Expenses", "مصروفات مدفوعة مقدماً", "prepayment"),
                ("110402", "Advances to Suppliers", "دفعات مقدمة للموردين", "prepayment"),
                ("110403", "Input VAT Recoverable", "ضريبة القيمة المضافة على المشتريات (مدخلات)", "tax_input", C),
                ("110404", "Advance Income Tax Payments", "دفعات مقدمة من ضريبة الدخل", "current_asset"),
                # Item #11 -- vendor-bill input VAT lands here instead of 110403 until a
                # Controller signs off on the matching ETA e-invoice (apps.einvoice.services.
                # signoff_match releases it from here into 110403).
                ("110405", "Input VAT — Unmatched (Pending ETA Match)", "ضريبة مدخلات غير مطابقة (في انتظار مطابقة الفاتورة الإلكترونية)",
                 "tax_input", C),
            ]),
        ]),
        ("12", "Non-Current Assets", "الأصول غير المتداولة", "group", [
            ("1201", "Property, Plant and Equipment", "الأصول الثابتة", "group", [
                ("120101", "Land", "أراضي", "fixed_asset"),
                ("120102", "Buildings", "مباني وإنشاءات", "fixed_asset"),
                ("120103", "Machinery and Equipment", "آلات ومعدات", "fixed_asset"),
                ("120104", "Motor Vehicles", "وسائل نقل وانتقال", "fixed_asset"),
                ("120105", "Furniture and Fixtures", "أثاث وتجهيزات", "fixed_asset"),
                ("120106", "Computers and IT Equipment", "أجهزة حاسب آلي ونظم معلومات", "fixed_asset"),
                ("120107", "Projects Under Construction", "مشروعات تحت التنفيذ", "capital_wip"),
            ]),
            ("1202", "Accumulated Depreciation", "مجمع الإهلاك", "group", [
                ("120202", "Accumulated Depreciation — Buildings", "مجمع إهلاك المباني", "accumulated_depreciation"),
                ("120203", "Accumulated Depreciation — Machinery", "مجمع إهلاك الآلات والمعدات",
                 "accumulated_depreciation"),
                ("120204", "Accumulated Depreciation — Vehicles", "مجمع إهلاك وسائل النقل", "accumulated_depreciation"),
                ("120205", "Accumulated Depreciation — Furniture", "مجمع إهلاك الأثاث", "accumulated_depreciation"),
                ("120206", "Accumulated Depreciation — IT Equipment", "مجمع إهلاك الحاسب الآلي",
                 "accumulated_depreciation"),
            ]),
            ("1203", "Intangible Assets", "الأصول غير الملموسة", "group", [
                ("120301", "Software and Licences", "برامج وتراخيص", "non_current_asset"),
                ("120302", "Accumulated Amortisation", "مجمع الاستهلاك", "accumulated_depreciation"),
            ]),
            ("1204", "Investments in Group Companies", "استثمارات في شركات المجموعة", "group", [
                # Carries the parent's cost of its stake in a subsidiary; eliminated against the
                # subsidiary's equity (capital + reserves + retained earnings) on consolidation.
                ("120401", "Investment in Subsidiaries", "استثمارات في شركات تابعة", "non_current_asset", IC),
                ("120402", "Investment in Associates", "استثمارات في شركات زميلة", "non_current_asset", IC),
            ]),
            ("1205", "Right-of-Use Assets", "حق استخدام الأصول المستأجرة", "group", [
                ("120501", "Right-of-Use Assets", "حق استخدام الأصول المستأجرة", "non_current_asset"),
                ("120502", "Accumulated Amortisation — Right-of-Use Assets",
                 "مجمع استهلاك حق استخدام الأصول المستأجرة", "accumulated_depreciation"),
            ]),
            ("1206", "Other Non-Current Assets", "أصول غير متداولة أخرى", "group", [
                ("120601", "Deferred Tax Asset", "أصول ضريبية مؤجلة", "deferred_tax_asset"),
            ]),
        ]),
    ]),
    ("2", "Liabilities", "الالتزامات", "group", "liability", [
        ("21", "Current Liabilities", "الالتزامات المتداولة", "group", [
            ("2101", "Trade Payables", "الموردون والدائنون", "group", [
                ("210101", "Accounts Payable — Trade", "الموردون", "payable", C),
                ("210102", "Goods Received Not Invoiced (GRNI)", "بضاعة مستلمة لم ترد فواتيرها", "grni", C),
                ("210103", "Notes Payable — Cheques Issued", "أوراق الدفع — شيكات صادرة", "notes_payable", C),
                ("210104", "Landed Costs Clearing", "حساب وسيط تكاليف الاستيراد", "current_liability"),
                ("210105", "Subcontracting Clearing", "حساب وسيط تصنيع لدى الغير", "current_liability"),
                ("210106", "Due to Related Companies", "مستحق لشركات ذات علاقة", "current_liability", IC),
            ]),
            ("2102", "Accruals", "مصروفات مستحقة", "group", [
                ("210201", "Accrued Salaries and Wages", "أجور ومرتبات مستحقة", "current_liability"),
                ("210202", "Accrued Expenses — Other", "مصروفات مستحقة أخرى", "current_liability"),
                ("210203", "Social Insurance Payable", "هيئة التأمينات الاجتماعية", "current_liability"),
            ]),
            ("2103", "Tax Liabilities", "الالتزامات الضريبية", "group", [
                ("210301", "Output VAT Payable", "ضريبة القيمة المضافة على المبيعات (مخرجات)", "tax_output", C),
                ("210302", "VAT Settlement Account", "حساب تسوية ضريبة القيمة المضافة", "current_liability"),
                ("210303", "Corporate Income Tax Payable", "ضريبة الدخل المستحقة", "current_liability"),
                ("210304", "Withholding Tax Payable (Discount & Addition)", "ضرائب الخصم والإضافة المستحقة",
                 "wht_payable", C),
                ("210305", "Payroll Income Tax Payable", "ضريبة كسب العمل المستحقة", "current_liability"),
                # Item #28 -- retyped from plain current_liability so a "Table/other ETA tax"
                # (Tax.Kind.OTHER) code can actually be pointed at it; stamp tax is itself one of
                # the FC's named examples of an "other" ETA tax type (table/entertainment/stamp).
                ("210306", "Stamp Tax Payable", "ضريبة الدمغة المستحقة", "other_tax_output", C),
            ]),
            ("2104", "Other Current Liabilities", "التزامات متداولة أخرى", "group", [
                ("210401", "Customer Advances / Deferred Revenue", "دفعات مقدمة من العملاء / إيرادات مؤجلة",
                 "current_liability"),
                ("210402", "Short-Term Borrowings", "قروض قصيرة الأجل", "current_liability", CF("financing")),
            ]),
            # Kept separate from ordinary trade payables -- these are balances with the
            # shareholders themselves, not with customers/suppliers.
            ("2105", "Due to Shareholders", "أرصدة المساهمين", "group", [
                ("210501", "Shareholders' Current Account — Credit Balance", "جاري المساهمين — دائن",
                 "current_liability"),
                ("210502", "Shareholder Loans", "قروض المساهمين", "current_liability"),
                ("210503", "Accrued Interest to Shareholders", "فوائد مستحقة للمساهمين", "current_liability"),
            ]),
        ]),
        ("22", "Non-Current Liabilities", "الالتزامات غير المتداولة", "group", [
            ("2201", "Long-Term Liabilities", "التزامات طويلة الأجل", "group", [
                ("220101", "Long-Term Loans", "قروض طويلة الأجل", "non_current_liability"),
                ("220102", "End-of-Service Benefits Provision", "مخصص مكافأة نهاية الخدمة", "non_current_liability"),
                ("220103", "Deferred Tax Liability", "التزامات ضريبية مؤجلة", "non_current_liability"),
                ("220104", "Lease Liabilities", "التزامات عقود الإيجار", "non_current_liability"),
                ("220105", "Deferred Income", "إيرادات مؤجلة غير متداولة", "deferred_income"),
            ]),
        ]),
    ]),
    ("3", "Equity", "حقوق الملكية", "group", "equity", [
        ("31", "Capital and Reserves", "رأس المال والاحتياطيات", "group", [
            ("3101", "Share Capital", "رأس المال", "group", [
                ("310101", "Paid-up Capital", "رأس المال المدفوع", "equity"),
            ]),
            ("3102", "Reserves", "الاحتياطيات", "group", [
                ("310201", "Legal Reserve", "الاحتياطي القانوني", "equity"),
                ("310202", "General Reserve", "احتياطي عام", "equity"),
            ]),
            # Group-consolidation-only: the portion of a non-wholly-owned subsidiary's equity
            # not attributable to the parent. Only ever posted to by the elimination engine.
            ("3103", "Non-Controlling Interests", "حقوق الملكية غير المسيطرة", "group", [
                ("310301", "Non-Controlling Interests", "حقوق الملكية غير المسيطرة", "equity", IC),
            ]),
        ]),
        ("32", "Retained Earnings", "الأرباح المرحلة", "group", [
            ("3201", "Accumulated Results", "نتائج الأعمال المتراكمة", "group", [
                ("320101", "Retained Earnings", "أرباح (خسائر) مرحلة", "retained_earnings"),
                ("320102", "Opening Balance Equity", "حساب وسيط الأرصدة الافتتاحية", "equity"),
            ]),
        ]),
    ]),
    ("4", "Revenue", "الإيرادات", "group", "income", [
        ("41", "Operating Revenue", "إيرادات النشاط", "group", [
            ("4101", "Sales", "المبيعات", "group", [
                ("410101", "Sales — Goods", "مبيعات بضائع", "revenue"),
                ("410102", "Sales — Services", "إيرادات خدمات", "revenue"),
                ("410103", "Sales Returns and Allowances", "مردودات ومسموحات المبيعات", "revenue"),
                ("410104", "Export Sales", "مبيعات تصدير", "revenue"),
                # Sales to another company in the same group. Kept separate from ordinary Sales
                # so the consolidation engine can find and eliminate 100% of it by account, not
                # by trying to detect intercompany transactions after the fact.
                ("410105", "Intercompany Sales", "مبيعات بين شركات المجموعة", "revenue", IC),
            ]),
        ]),
        ("42", "Other Income", "إيرادات أخرى", "group", [
            ("4201", "Non-Operating Income", "إيرادات غير تشغيلية", "group", [
                ("420101", "Realised Foreign Exchange Gain", "أرباح فروق عملة محققة", "other_income"),
                ("420102", "Miscellaneous Income", "إيرادات متنوعة", "other_income"),
                ("420103", "Gain on Disposal of Fixed Assets", "أرباح رأسمالية (بيع أصول ثابتة)", "other_income"),
                ("420104", "Unrealised Foreign Exchange Gain", "أرباح فروق عملة غير محققة (إعادة تقييم)",
                 "other_income"),
                ("420105", "Interest Income", "فوائد دائنة", "other_income"),
                ("420106", "Intercompany Interest Income", "فوائد دائنة من شركات المجموعة", "other_income", IC),
            ]),
        ]),
    ]),
    ("5", "Expenses", "المصروفات", "group", "expense", [
        ("51", "Cost of Sales", "تكلفة المبيعات", "group", [
            ("5101", "Cost of Goods Sold", "تكلفة البضاعة المباعة", "group", [
                ("510101", "Cost of Goods Sold", "تكلفة البضاعة المباعة", "cost_of_sales"),
                ("510102", "Purchase Price Variance", "فروق أسعار المشتريات", "cost_of_sales"),
                ("510103", "Inventory Adjustments and Shrinkage", "فروق جرد وتسويات المخزون", "cost_of_sales"),
                # Mirror of 410105 Intercompany Sales -- lets the elimination engine net
                # intercompany revenue against intercompany cost of sales by account, and
                # restate any unsold stock at group (not intercompany) cost.
                ("510104", "Intercompany Cost of Sales", "تكلفة مبيعات بين شركات المجموعة", "cost_of_sales", IC),
            ]),
            ("5102", "Production Costs", "تكاليف الإنتاج", "group", [
                ("510201", "Direct Labour — Actual", "الأجور المباشرة الفعلية", "cost_of_sales"),
                ("510202", "Manufacturing Overhead — Actual", "التكاليف الصناعية غير المباشرة الفعلية",
                 "cost_of_sales"),
                ("510203", "Labour Absorbed into Production", "أجور محملة على الإنتاج", "cost_of_sales"),
                ("510204", "Overhead Absorbed into Production", "تكاليف غير مباشرة محملة على الإنتاج",
                 "cost_of_sales"),
                ("510205", "Production Scrap and Variances", "تالف وفروق الإنتاج", "cost_of_sales"),
            ]),
        ]),
        ("52", "Operating Expenses", "المصروفات التشغيلية", "group", [
            ("5201", "Employee Costs", "تكاليف العاملين", "group", [
                ("520101", "Salaries and Wages", "الأجور والمرتبات", "expense"),
                ("520102", "Employee Benefits and Allowances", "مزايا وبدلات العاملين", "expense"),
                ("520103", "Social Insurance — Employer Share", "حصة صاحب العمل في التأمينات الاجتماعية", "expense"),
                ("520104", "End-of-Service Benefits Expense", "مصروف مكافأة نهاية الخدمة", "expense"),
            ]),
            ("5202", "Premises Costs", "مصروفات المقرات", "group", [
                ("520201", "Rent", "الإيجارات", "expense"),
                ("520202", "Utilities", "كهرباء ومياه وغاز", "expense"),
                ("520203", "Repairs and Maintenance", "صيانة وإصلاحات", "expense"),
            ]),
            ("5203", "General and Administrative", "مصروفات عمومية وإدارية", "group", [
                ("520301", "Office Supplies", "أدوات مكتبية ومطبوعات", "expense"),
                ("520302", "Telecommunications and Internet", "اتصالات وإنترنت", "expense"),
                ("520303", "Professional and Legal Fees", "أتعاب مهنية وقانونية", "expense"),
                ("520304", "Insurance", "تأمين", "expense"),
                ("520305", "Travel and Accommodation", "سفر وانتقالات", "expense"),
                ("520306", "Bank Charges", "مصروفات وعمولات بنكية", "expense"),
                ("520307", "Software Subscriptions", "اشتراكات برامج", "expense"),
                ("520308", "Stamp Tax and Government Fees", "ضريبة دمغة ورسوم حكومية", "expense"),
            ]),
            ("5204", "Selling and Marketing", "مصروفات بيعية وتسويقية", "group", [
                ("520401", "Advertising and Marketing", "دعاية وإعلان", "expense"),
                ("520402", "Delivery and Freight Out", "مصروفات نقل وشحن للعملاء", "expense"),
            ]),
            ("5205", "Depreciation and Amortisation", "الإهلاكات والاستهلاكات", "group", [
                ("520501", "Depreciation Expense", "مصروف الإهلاك", "depreciation"),
                ("520502", "Amortisation Expense", "مصروف استهلاك الأصول غير الملموسة", "depreciation"),
                ("520503", "Amortisation Expense — Right-of-Use Assets",
                 "مصروف استهلاك حق استخدام الأصول المستأجرة", "depreciation"),
            ]),
        ]),
        ("53", "Other Expenses", "مصروفات أخرى", "group", [
            ("5301", "Finance and Other Costs", "مصروفات تمويلية وأخرى", "group", [
                ("530101", "Realised Foreign Exchange Loss", "خسائر فروق عملة محققة", "other_expense"),
                ("530102", "Interest Expense", "فوائد مدينة", "other_expense"),
                ("530103", "Corporate Income Tax Expense", "ضريبة الدخل", "other_expense"),
                ("530104", "Loss on Disposal of Fixed Assets", "خسائر رأسمالية (بيع أصول ثابتة)", "other_expense"),
                ("530105", "Unrealised Foreign Exchange Loss", "خسائر فروق عملة غير محققة (إعادة تقييم)",
                 "other_expense"),
                ("530106", "Intercompany Interest Expense", "فوائد مدينة لشركات المجموعة", "other_expense", IC),
                ("530107", "Interest Expense — Leases", "فوائد مدينة على عقود الإيجار", "other_expense"),
            ]),
        ]),
    ]),
]

# AccountingSettings field -> account code
DEFAULT_ACCOUNTS = {
    "receivable_account": "110201", "payable_account": "210101", "grni_account": "210102",
    "price_variance_account": "510102", "inventory_adjustment_account": "510103",
    "fx_gain_account": "420101", "fx_loss_account": "530101", "retained_earnings_account": "320101",
    "opening_equity_account": "320102", "cheques_receivable_account": "110205",
    "cheques_payable_account": "210103", "unrealized_fx_gain_account": "420104",
    "unrealized_fx_loss_account": "530105", "asset_disposal_gain_account": "420103",
    "asset_disposal_loss_account": "530104", "landed_cost_clearing_account": "210104",
    "wip_account": "110304", "labour_absorbed_account": "510203", "overhead_absorbed_account": "510204",
    "production_scrap_account": "510205", "subcontracting_clearing_account": "210105",
    "cheque_bounce_fee_account": "520306", "vat_input_unmatched_account": "110405",
    "salaries_expense_account": "520101", "social_insurance_expense_account": "520103",
    "social_insurance_payable_account": "210203", "payroll_tax_payable_account": "210305",
    "accrued_salaries_account": "210201", "consignment_out_account": "110306",
}
