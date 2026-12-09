"""Every permission in the system. Roles are bundles of these codes."""

CATALOG = {
    # Administration
    "core.company.view": "View company settings",
    "core.company.manage": "Edit company settings, lock date",
    "core.currency.manage": "Manage currencies and exchange rates",
    "core.costcenter.manage": "Manage cost centers",
    "core.project.manage": "Manage projects",
    "core.sector.manage": "Manage sectors",
    "core.branch.manage": "Manage branches",
    "iam.user.view": "View users",
    "iam.user.manage": "Create/disable users, assign roles",
    "iam.role.manage": "Create and edit roles",
    "iam.team.manage": "Create/edit teams (Inventory, Procurement, ...) and assign their members/lead",
    "audit.log.view": "View the audit trail",
    "integrations.apikey.manage": "Manage integration API keys",
    "integrations.webhook.manage": "Manage webhooks",
    # General ledger
    "ledger.account.view": "View chart of accounts",
    "ledger.account.manage": "Create/edit accounts in the chart of accounts",
    "ledger.journal.manage": "Create/edit journals",
    "ledger.tax.manage": "Manage tax codes",
    "ledger.entry.view": "View journal entries",
    "ledger.entry.create": "Create draft journal entries",
    "ledger.entry.post": "Post journal entries",
    "ledger.entry.reverse": "Reverse posted entries",
    "ledger.period.manage": "Create fiscal years and periods",
    "ledger.period.close": "Close / reopen fiscal periods",
    "ledger.period.lock": "Permanently lock fiscal periods",
    "ledger.period.post_closed": "Post into a closed (not locked) period",
    "ledger.year.close": "Run year-end closing",
    "ledger.report.view": "View financial reports",
    "ledger.cit_worksheet.manage": "Manage the corporate income tax computation worksheet",
    # Partners
    "partners.partner.view": "View customers and vendors",
    "partners.partner.manage": "Create/edit customers and vendors",
    "partners.credit_limit.manage": "Change customer credit limits",
    "partners.bank_change.verify": "Confirm vendor/customer bank-detail changes by independent callback",
    "partners.statement.email": "Email account statements to the partner",
    # Inventory
    "inventory.product.view": "View products",
    "inventory.product.manage": "Create/edit products, categories, warehouses",
    "inventory.stock.view": "View stock levels and moves",
    "inventory.stock.move": "Validate receipts and deliveries",
    "inventory.stock.adjust": "Post inventory adjustments",
    "inventory.valuation.view": "View inventory valuation",
    # Sales
    "sales.order.view": "View quotations and sales orders",
    "sales.order.create": "Create quotations and sales orders",
    "sales.order.confirm": "Confirm sales orders",
    "sales.order.cancel": "Cancel sales orders",
    # Purchasing
    "purchasing.order.view": "View purchase orders",
    "purchasing.order.create": "Create purchase orders",
    "purchasing.order.confirm": "Confirm purchase orders",
    "purchasing.order.cancel": "Cancel purchase orders",
    # AR / AP
    "billing.invoice.view": "View customer invoices and credit notes",
    "billing.invoice.create": "Create draft customer invoices",
    "billing.invoice.post": "Post customer invoices",
    "billing.invoice.cancel": "Cancel / credit customer invoices",
    "billing.bill.view": "View vendor bills",
    "billing.bill.create": "Create draft vendor bills",
    "billing.bill.post": "Post vendor bills",
    "billing.bill.cancel": "Cancel / debit vendor bills",
    "billing.invoice.email": "Email customer invoices and credit notes to the customer",
    "billing.bill.email": "Email vendor bills and debit notes to the vendor",
    "billing.invoice.write_off": "Write off an uncollectible customer invoice balance as bad debt",
    "billing.payment.view": "View payments",
    "billing.payment.create": "Create draft payments",
    "billing.payment.post": "Post payments and allocations",
    # Cheques & banking
    "billing.cheque.manage": "Deposit, clear and bounce cheques",
    "banking.statement.view": "View bank statements and reconciliations",
    "banking.statement.manage": "Import statements and reconcile bank accounts",
    # Fixed assets
    "assets.asset.view": "View the fixed-asset register",
    "assets.asset.manage": "Register and confirm fixed assets",
    "assets.depreciation.run": "Post depreciation",
    "assets.asset.dispose": "Dispose of fixed assets",
    # Leases (right-of-use)
    "assets.lease.view": "View the lease register",
    "assets.lease.manage": "Register and confirm leases",
    "assets.lease.run": "Post lease amortization",
    "assets.lease.modify": "Remeasure a running lease's rate, term, or payment",
    "assets.lease.terminate": "Terminate a lease early",
    # E-invoicing (ETA)
    "einvoice.document.view": "View e-invoice submissions",
    "einvoice.document.submit": "Submit, refresh and resubmit e-invoices",
    "einvoice.document.cancel": "Request cancellation of e-invoices on ETA",
    "einvoice.settings.manage": "Configure the ETA connection",
    "einvoice.vendor_match.signoff": "Sign off a vendor e-invoice match, releasing withheld input VAT",
    # Planning
    "planning.budget.view": "View budgets and budget-vs-actual",
    "planning.budget.manage": "Create and approve budgets",
    "planning.recurring.manage": "Manage recurring journal entries",
    # Period-end & data
    "ledger.revaluation.run": "Run foreign-currency revaluation",
    "ledger.import.run": "Import opening balances and journal spreadsheets",
    "inventory.landed_cost.manage": "Create and post landed costs",
    # Production
    "manufacturing.order.view": "View manufacturing orders and BOMs",
    "manufacturing.order.manage": "Create and run manufacturing orders",
    "manufacturing.bom.manage": "Maintain bills of materials and work centers",
    # Approvals
    "approvals.request.view": "View approval requests",
    "approvals.request.decide": "Approve or reject requests (within limit)",
    "approvals.rule.manage": "Configure approval rules",
}

# audit.log.view is deliberately excluded from this auto-generated "every *.view code" bundle --
# despite the name matching the ".view" suffix pattern, it is a sensitive, independently-gated
# permission (see item #3 below) that must only reach the roles that explicitly list it (CFO,
# Auditor, System Administrator), never anything that inherits VIEW_ALL (Clerk..Controller).
VIEW_ALL = [c for c in CATALOG if c.endswith(".view") and c != "audit.log.view"] + \
    ["ledger.report.view", "inventory.valuation.view"]

CLERK = VIEW_ALL + [
    "ledger.entry.create", "billing.invoice.create", "billing.bill.create", "billing.payment.create",
    "sales.order.create", "purchasing.order.create",
]
ACCOUNTANT = CLERK + [
    "ledger.entry.post", "billing.invoice.post", "billing.bill.post", "billing.payment.post",
    "sales.order.confirm", "purchasing.order.confirm", "inventory.stock.move", "approvals.request.decide",
    "billing.cheque.manage", "banking.statement.manage", "einvoice.document.submit", "manufacturing.order.manage",
    "billing.invoice.email", "billing.bill.email", "partners.statement.email",
]
SENIOR = ACCOUNTANT + [
    "ledger.entry.reverse", "partners.partner.manage", "inventory.product.manage", "inventory.stock.adjust",
    "billing.invoice.cancel", "billing.bill.cancel", "sales.order.cancel", "purchasing.order.cancel",
    "core.costcenter.manage", "core.project.manage", "core.sector.manage", "core.branch.manage", "assets.asset.manage",
    "assets.lease.manage",
    "inventory.landed_cost.manage",
    "planning.recurring.manage",
    "manufacturing.bom.manage", "einvoice.document.cancel",
]
CONTROLLER = SENIOR + [
    "ledger.account.manage", "ledger.journal.manage", "ledger.period.manage",
    "ledger.period.close", "ledger.period.post_closed", "partners.credit_limit.manage",
    "partners.bank_change.verify",
    "core.currency.manage", "approvals.rule.manage", "assets.depreciation.run",
    "assets.lease.run",
    "assets.asset.dispose", "assets.lease.terminate", "assets.lease.modify", "billing.invoice.write_off",
    "ledger.revaluation.run", "ledger.import.run",
    "planning.budget.manage",
    "ledger.cit_worksheet.manage",
    # ledger.tax.manage and einvoice.settings.manage are still held here (Controller remains the
    # day-to-day owner of tax codes / ETA config), but a *rate*/setting *change* additionally goes
    # through maker-checker (see apps.ledger.services.request_tax_rate_change and
    # apps.einvoice.services.request_eta_settings_change) requiring CFO approval -- see item #3.
    "ledger.tax.manage", "einvoice.settings.manage",
    # Item #11 -- Controller sign-off on a vendor e-invoice/bill match; releases the input VAT
    # that post_invoice withheld pending that review (see apps.einvoice.services.signoff_match).
    "einvoice.vendor_match.signoff",
    # The Controller/CFO is typically the person who actually set up the company (see
    # apps.core.services._grant_submitter_membership) -- they need to be able to hire/assign roles
    # and stand up department teams themselves, not just the System Administrator. Narrower than
    # core.company.manage (CFO-only) since it doesn't touch company settings, just people/roles/teams.
    # iam.user.view -- the Controller already holds iam.user.manage (full user CRUD, above); this
    # just lets them list users too, which apps.ledger.serializers.JournalSerializer's custodian
    # picker (item #26, Journal.custodian) needs to be usable to the person who actually sets up
    # imprest funds (ledger.journal.manage, also Controller-tier).
    "iam.user.view", "iam.user.manage", "iam.role.manage", "iam.team.manage",
]
# audit.log.view deliberately NOT included in CONTROLLER (Level 4): per FC's review (Section 17,
# item 5), Level 4 concentrated too much (chart of accounts, taxes, closing, posting into closed
# periods, ETA settings, AND the audit log). Audit-log read access moves to Level 5 (CFO, below)
# and to the independent Auditor/Admin roles, which already carry it.
CFO = CONTROLLER + ["ledger.period.lock", "ledger.year.close", "core.company.manage", "audit.log.view"]
AUDITOR = VIEW_ALL + ["audit.log.view"]
ADMIN = ["iam.user.view", "iam.user.manage", "iam.role.manage", "iam.team.manage", "core.company.view",
         "audit.log.view", "integrations.apikey.manage", "integrations.webhook.manage"]

# Inventory department ladder: day-to-day stock handling vs. full product/valuation ownership.
INVENTORY_OFFICER = ["inventory.product.view", "inventory.stock.view", "inventory.stock.move"]
INVENTORY_MANAGER = sorted(set(INVENTORY_OFFICER + [
    "inventory.product.manage", "inventory.stock.adjust", "inventory.valuation.view",
    "inventory.landed_cost.manage", "approvals.request.decide",
]))

# Procurement department ladder: raising/placing orders vs. confirming them and managing vendors.
PROCUREMENT_OFFICER = ["purchasing.order.view", "purchasing.order.create", "partners.partner.view",
                       "inventory.product.view"]
PROCUREMENT_MANAGER = sorted(set(PROCUREMENT_OFFICER + [
    "purchasing.order.confirm", "purchasing.order.cancel", "partners.partner.manage",
    "approvals.request.decide",
]))

# name, level, permissions, approval_limit (None = unlimited)
DEFAULT_ROLES = [
    ("Accounting Clerk", 1, CLERK, "0"),
    ("Accountant", 2, ACCOUNTANT, "10000"),
    ("Senior Accountant", 3, SENIOR, "50000"),
    ("Financial Controller", 4, CONTROLLER, "250000"),
    ("CFO / Finance Director", 5, CFO, None),
    ("Auditor (read-only)", 0, AUDITOR, "0"),
    # Same permission set as Auditor (every .view permission plus audit.log.view, no .manage/
    # .post/.decide anything) -- deliberately reuses AUDITOR rather than a new bundle, since "see
    # everything about my own company, change nothing" is exactly what Auditor already is. Only
    # level differs (5, not 0): this role represents the company's own top executive, so for
    # role-assignment anti-escalation (a holder of Role X can't grant a Role above their own
    # level) they should outrank everyone they might ever need to review, not sit at the floor.
    # A company-level role, NOT the platform GlobalRole "CEO" (apps.iam.permissions_catalog
    # .GLOBAL_DEFAULT_ROLES) -- holding this grants no cross-company reach and none of
    # company.create/activate/etc.; a Membership scopes it to exactly one company, same as any
    # other company-level role. Named "(read-only)" to make that distinction visible wherever
    # roles are listed, since the two are easy to confuse when assigning someone.
    ("Company CEO (read-only)", 5, AUDITOR, "0"),
    ("System Administrator", 0, ADMIN, "0"),
    ("Inventory Officer", 1, INVENTORY_OFFICER, "0"),
    ("Inventory Manager", 3, INVENTORY_MANAGER, "25000"),
    ("Procurement Officer", 1, PROCUREMENT_OFFICER, "0"),
    ("Procurement Manager", 3, PROCUREMENT_MANAGER, "50000"),
]

# Company-independent permissions: cross-company/central authority that doesn't belong to any
# single company's Role/Membership (CEO, central Controller, central Accounting Manager).
GLOBAL_CATALOG = {
    "company.create": "Start a new company (draft) for provisioning",
    "company.submit": "Submit a draft company for CEO approval",
    "company.activate": "Give final CEO approval to activate a pending company",
    "company.reject": "Reject a company pending approval",
    "company.module.manage": "Enable/disable modules on a company",
    "membership.grant_any_company": "Grant/edit team membership and roles in any company",
    "presence.view_team": "View the team activity / presence portal",
    "report.intercompany": "View the intercompany reconciliation report across companies",
    "report.consolidated": "View the consolidated / group financial report across companies",
    "report.consolidated_eliminate": "Run the intercompany elimination entry for a consolidation group",
    "ops.backup.manage": "Trigger an on-demand backup and view backup status",
    "company.deactivate": "See and decide a company deactivation request (one of the three "
                           "required sign-offs: Central Financial Controller, Central Accounting "
                           "Manager, CEO -- see apps.core.models.CompanyDeactivationRequest)",
}

GLOBAL_CONTROLLER = ["company.create", "company.submit", "company.module.manage",
                      "membership.grant_any_company", "presence.view_team",
                      "report.intercompany", "report.consolidated", "report.consolidated_eliminate",
                      "ops.backup.manage", "company.deactivate"]
GLOBAL_ACCOUNTING_MANAGER = ["company.create", "company.submit", "membership.grant_any_company",
                              "presence.view_team", "report.intercompany", "report.consolidated",
                              "company.deactivate"]
GLOBAL_CEO = list(GLOBAL_CATALOG)

# name, level, permissions
GLOBAL_DEFAULT_ROLES = [
    ("Central Financial Controller", 4, GLOBAL_CONTROLLER),
    ("Central Accounting Manager", 3, GLOBAL_ACCOUNTING_MANAGER),
    ("CEO", 5, GLOBAL_CEO),
]
