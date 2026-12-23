"""Additional business invariants; no inference from absent evidence or provider writes.

Each registration compares typed facts on a single immutable business scope.
'comparable' flags must be established by the trusted importer, not guessed.
A disabled comparison is UNKNOWN, not recovery.
"""
def register(add, B, N, S, T, C, D, enum, delayed):
    def when(flag, condition):
        return condition if flag else None
    # Commerce: independently verified checkout, price and order-ledger facts.
    add("ops_checkout_quote_mismatch","commerce","checkout_quote","Accepted quote differs from captured checkout total",
        "Compare the customer-accepted final quote with the committed order total, including currency and all fees.",
        {"quote_comparable":B,"accepted_total":N,"committed_total":N,"tolerance":N,"currency":C},
        lambda f,t:when(f["quote_comparable"],abs(f["accepted_total"]-f["committed_total"])>f["tolerance"]),("accepted_total","committed_total"))
    add("ops_order_total_arithmetic","commerce","order_ledger","Order total disagrees with recorded components",
        "Reconcile net line amounts, line taxes, shipping, fees and adjustments with the declared order total.",
        {"components_complete":B,"line_net":S,"line_tax":S,"shipping_total":S,"shipping_tax":S,"fee_total":S,"fee_tax":S,"order_total":N,"tolerance":N,"currency":C},
        lambda f,t:when(f["components_complete"],abs(sum(f[k] for k in ("line_net","line_tax","shipping_total","shipping_tax","fee_total","fee_tax"))-f["order_total"])>f["tolerance"]))
    add("ops_sale_below_price_floor","commerce","price_floor","Committed unit price below approved floor",
        "Check the authorized floor, approved exceptions, currency and comparable unit price.",
        {"floor_applies":B,"minimum_price":N,"actual_price":N,"currency":C},
        lambda f,t:when(f["floor_applies"],f["actual_price"]<f["minimum_price"]),("minimum_price","actual_price"))
    add("ops_discount_exceeds_authority","commerce","discount_grant","Granted discount exceeds approved limit",
        "Review the applicable authorized discount cap and applied discount amount.",
        {"cap_applies":B,"approved_discount":N,"applied_discount":N,"currency":C},
        lambda f,t:when(f["cap_applies"],f["applied_discount"]>f["approved_discount"]),("approved_discount","applied_discount"))
    add("ops_coupon_redemption_excess","commerce","coupon_redemption","Coupon redemptions exceed permitted uses",
        "Check unique successful uses against the explicitly configured coupon scope and limit.",
        {"limit_applies":B,"permitted_uses":N,"successful_uses":N},
        lambda f,t:when(f["limit_applies"],f["successful_uses"]>f["permitted_uses"]),("permitted_uses","successful_uses"))
    add("ops_order_quantity_mismatch","commerce","order_line","Accepted and committed order quantities differ",
        "Compare accepted checkout quantity with the committed line in the same SKU, variant and unit.",
        {"line_comparable":B,"accepted_qty":N,"committed_qty":N},
        lambda f,t:when(f["line_comparable"],f["accepted_qty"]!=f["committed_qty"]),("accepted_qty","committed_qty"))
    # Payment: split allocations and payment authorization integrity.
    add("ops_tender_allocation_mismatch","payment_lifecycle","tender_group","Finalized tender allocations do not equal order payment obligation",
        "Review the complete split-tender allocations, including gift cards and approved credits, in one currency.",
        {"tender_complete":B,"required_total":N,"allocated_total":N,"currency":C},
        lambda f,t:when(f["tender_complete"],f["required_total"]!=f["allocated_total"]),("required_total","allocated_total"))
    add("ops_capture_exceeds_authorization","payment_lifecycle","capture_limit","Captured amount exceeds approved authorization",
        "Check final authorized capture ceiling, including authorized incremental amounts, and actual captured total.",
        {"limit_comparable":B,"authorized_amount":N,"captured_amount":N,"currency":C},
        lambda f,t:when(f["limit_comparable"],f["captured_amount"]>f["authorized_amount"]),("authorized_amount","captured_amount"))
    add("ops_payment_currency_mismatch","payment_lifecycle","payment_currency","Payment currency differs from agreed presentment currency",
        "Check the presentment currencies, not settlement currency or intentional FX conversion.",
        {"currency_comparable":B,"agreed_currency":C,"paid_currency":C},
        lambda f,t:when(f["currency_comparable"],f["agreed_currency"]!=f["paid_currency"]),("agreed_currency","paid_currency"))
    add("ops_voided_authorization_captured","payment_lifecycle","void_capture","Capture recorded after confirmed authorization void",
        "Review processor lifecycle ordering and confirmed void/capture timestamps; never retry or reverse automatically.",
        {"lifecycle_comparable":B,"void_at":T,"capture_at":T,"captured_amount":N,"currency":C},
        lambda f,t:when(f["lifecycle_comparable"],f["capture_at"]>f["void_at"] and f["captured_amount"]>0),("void_at","capture_at"))
    add("ops_dispute_refund_overlap","payment_lifecycle","dispute_refund","Settled refund overlaps an unreversed dispute debit",
        "Reconcile finalized dispute debit and successful refund on the same portion of the original charge; review any reversals.",
        {"overlap_verified":B,"net_dispute_debit":N,"overlapping_refund":N,"currency":C},
        lambda f,t:when(f["overlap_verified"],f["net_dispute_debit"]>0 and f["overlapping_refund"]>0),("net_dispute_debit","overlapping_refund"))
    # Refund/return ledger: independent of the original payment-level cumulative check.
    add("ops_order_refund_excess","refunds","order_refund_ledger","Order refund credits exceed recorded order total",
        "Review the order's complete refund-credit list and total; this is an order ledger check, not proof of bank refunds.",
        {"refunds_complete":B,"order_total":N,"refund_total":N,"currency":C},
        lambda f,t:when(f["refunds_complete"],f["refund_total"]>f["order_total"]))
    add("ops_refund_approval_excess","refunds","refund_approval","Completed refund exceeds approved refund amount",
        "Compare the approved refund ceiling with the final successful refund for the same request.",
        {"approval_comparable":B,"approved_amount":N,"refunded_amount":N,"currency":C},
        lambda f,t:when(f["approval_comparable"],f["refunded_amount"]>f["approved_amount"]),("approved_amount","refunded_amount"))
    add("ops_refund_credit_mismatch","refunds","refund_credit","Completed credit note differs from processor refund",
        "Compare finalized payment refund and its allocated accounting credit, excluding other credit methods.",
        {"credit_comparable":B,"credit_amount":N,"processor_refund":N,"currency":C},
        lambda f,t:when(f["credit_comparable"],f["credit_amount"]!=f["processor_refund"]),("credit_amount","processor_refund"))
    add("ops_return_quantity_excess","refunds","return_line","Received return units exceed authorized return quantity",
        "Compare inspected receipt quantity with the authorized return line, SKU and unit.",
        {"return_comparable":B,"authorized_qty":N,"received_qty":N},
        lambda f,t:when(f["return_comparable"],f["received_qty"]>f["authorized_qty"]),("authorized_qty","received_qty"))
    add("ops_restock_before_inspection","refunds","return_restock","Returned units made sellable before required inspection",
        "Verify inspected sellable quantity against units added back to sellable inventory.",
        {"inspection_required":B,"approved_sellable_qty":N,"restocked_sellable_qty":N},
        lambda f,t:when(f["inspection_required"],f["restocked_sellable_qty"]>f["approved_sellable_qty"]),("approved_sellable_qty","restocked_sellable_qty"))
    # Inventory: additional invariants beyond negative stock and reservation counts.
    add("ops_stock_status_inconsistent","inventory","stock_status","Managed product marked in stock with no available quantity",
        "Review the provider's stock status, managed quantity and backorder policy; do not change listing automatically.",
        {"managed":B,"backorders_allowed":B,"stock_quantity":S,"stock_status":enum("instock","outofstock","onbackorder")},
        lambda f,t:when(f["managed"] and not f["backorders_allowed"],f["stock_quantity"]<=0 and f["stock_status"]=="instock"))
    add("ops_stock_above_maximum","inventory","stock_maximum","Stock exceeds approved storage maximum",
        "Inspect the applicable SKU/location capacity and current stock balance.",
        {"maximum_applies":B,"maximum_qty":N,"on_hand":S},
        lambda f,t:when(f["maximum_applies"],f["on_hand"]>f["maximum_qty"]),("maximum_qty","on_hand"),severity="medium")
    add("ops_stock_movement_mismatch","inventory","stock_movement","Closing stock does not reconcile with movement ledger",
        "Use a complete cutoff-aligned ledger: opening stock plus all signed movements must match closing book stock.",
        {"movement_complete":B,"opening_qty":S,"net_movement":S,"closing_qty":S,"tolerance":N},
        lambda f,t:when(f["movement_complete"],abs(f["opening_qty"]+f["net_movement"]-f["closing_qty"])>f["tolerance"]))
    add("ops_expired_lot_sellable","inventory","lot_expiry","Expired lot still recorded as sellable",
        "Check the authoritative lot expiry cutoff and sellable balance; escalate for authorized quarantine.",
        {"expiry_applies":B,"expiry_at":T,"sellable_qty":N},
        lambda f,t:when(f["expiry_applies"],t>=f["expiry_at"] and f["sellable_qty"]>0),("expiry_at","sellable_qty"))
    add("ops_quarantined_stock_sellable","inventory","lot_quarantine","Quarantined or recalled lot still recorded as sellable",
        "Compare the lot-specific hold or recall state with current sellable stock.",
        {"hold_active":B,"sellable_qty":N},
        lambda f,t:f["hold_active"] and f["sellable_qty"]>0,("hold_active","sellable_qty"))
    add("ops_reservation_release_overdue","inventory","reservation_release","Expired reservation still holding stock",
        "Verify release obligation, expiry and remaining reserved quantity; do not release automatically.",
        {"release_required":B,"release_due":T,"reserved_qty":N},
        lambda f,t:when(f["release_required"],delayed(f["reserved_qty"]>0,f["release_due"],t)),("release_due","reserved_qty"))
    # Logistics: distinct line/parcel and receiving failures.
    add("ops_wrong_sku_dispatched","logistics","dispatch_item","Dispatched SKU differs from authorized fulfilment SKU",
        "Compare opaque authorized and dispatched SKU sets for this single line, after approved substitutions.",
        {"sku_comparable":B,"authorized_skus":D,"dispatched_skus":D},
        lambda f,t:when(f["sku_comparable"],bool(set(f["dispatched_skus"])-set(f["authorized_skus"]))),("authorized_skus","dispatched_skus"))
    add("ops_delivery_without_dispatch","logistics","delivery_chain","Delivered parcel has no recorded dispatch",
        "Check complete warehouse and carrier records for this exact parcel; exclude approved direct-ship workflows.",
        {"dispatch_required":B,"delivered":B,"dispatch_recorded":B},
        lambda f,t:when(f["dispatch_required"],f["delivered"] and not f["dispatch_recorded"]),("delivered","dispatch_recorded"))
    add("ops_tracking_reused","logistics","tracking_group","Tracking reference assigned to multiple exclusive parcels",
        "Verify a carrier tracking reference is exclusive; exclude consolidation and multi-piece shipments.",
        {"exclusive_tracking":B,"active_parcel_ids":D},
        lambda f,t:when(f["exclusive_tracking"],len(f["active_parcel_ids"])>1))
    add("ops_shipment_after_cancel","logistics","cancelled_shipment","Shipment dispatched after effective cancellation",
        "Check the cancellation cutoff, dispatch event and any authorized exception.",
        {"cancel_applies":B,"cancel_at":T,"dispatch_at":T},
        lambda f,t:when(f["cancel_applies"],f["dispatch_at"]>f["cancel_at"]),("cancel_at","dispatch_at"))
    add("ops_return_in_transit_overdue","logistics","return_shipment","Required reverse-logistics receipt overdue",
        "Inspect return carrier state and warehouse receipt deadline; investigate rather than assume loss.",
        {"receipt_required":B,"received":B,"receipt_due":T},
        lambda f,t:when(f["receipt_required"],delayed(not f["received"],f["receipt_due"],t)),("received","receipt_due"))
    # Subscription billing/entitlement integrity, not customer messaging.
    add("ops_duplicate_subscription_invoice","subscription","subscription_invoice_group","Multiple active invoices for one exclusive billing cycle",
        "Compare distinct active invoice IDs for the same subscription and billing period; exclude valid installments.",
        {"exclusive_invoice":B,"active_invoice_ids":D},
        lambda f,t:when(f["exclusive_invoice"],len(f["active_invoice_ids"])>1))
    add("ops_subscription_rate_mismatch","subscription","subscription_rate","Billed base subscription amount differs from contracted rate",
        "Compare the agreed rate for the billing period with the base billed amount excluding taxes, extras and prorations.",
        {"rate_comparable":B,"contract_amount":N,"billed_amount":N,"currency":C},
        lambda f,t:when(f["rate_comparable"],f["contract_amount"]!=f["billed_amount"]),("contract_amount","billed_amount"))
    add("ops_trial_billed_early","subscription","trial_billing","Subscription charged before agreed free-trial end",
        "Verify the trial's effective free period and actual charge; exclude approved add-ons and early conversion.",
        {"free_trial_applies":B,"trial_end":T,"charge_at":T,"charged_amount":N,"currency":C},
        lambda f,t:when(f["free_trial_applies"],f["charge_at"]<f["trial_end"] and f["charged_amount"]>0),("trial_end","charge_at"))
    add("ops_cancelled_access_overdue","subscription","cancelled_access","Access remains active after required cancellation cutoff",
        "Check entitlement termination policy, final grace cutoff and observed service access.",
        {"termination_required":B,"entitlement_active":B,"termination_due":T},
        lambda f,t:when(f["termination_required"],delayed(f["entitlement_active"],f["termination_due"],t)),("entitlement_active","termination_due"))
    # Accounting: invoice balance, liability, journal and bank reconciliation.
    add("ops_invoice_balance_mismatch","accounting","invoice_balance","Invoice total does not reconcile to paid, credited and outstanding amounts",
        "Compare the invoice summary totals in its currency; exclude unsupported withholding or adjustments.",
        {"balance_comparable":B,"invoice_total":N,"amount_paid":N,"amount_credited":N,"amount_due":N,"tolerance":N,"currency":C},
        lambda f,t:when(f["balance_comparable"],abs(f["invoice_total"]-f["amount_paid"]-f["amount_credited"]-f["amount_due"])>f["tolerance"]))
    add("ops_paid_invoice_outstanding","accounting","invoice_balance","Invoice marked paid with positive outstanding balance",
        "Review invoice status and outstanding amount in the authoritative accounting record.",
        {"marked_paid":B,"amount_due":N,"currency":C},
        lambda f,t:f["marked_paid"] and f["amount_due"]>0)
    add("ops_vendor_bill_overdue","accounting","payable","Approved vendor bill balance overdue",
        "Review the approved payable, actual outstanding balance and agreed due date; do not issue payment.",
        {"payment_required":B,"amount_due":N,"payment_due":T,"currency":C},
        lambda f,t:when(f["payment_required"],delayed(f["amount_due"]>0,f["payment_due"],t)))
    add("ops_journal_unbalanced","accounting","journal","Posted journal debit and credit totals differ",
        "Verify every line of the posted journal in one accounting currency before reconciliation.",
        {"journal_complete":B,"debits":N,"credits":N,"currency":C},
        lambda f,t:when(f["journal_complete"],f["debits"]!=f["credits"]))
    add("ops_bank_ledger_balance_mismatch","accounting","bank_balance","Statement closing balance differs from reconciled ledger balance",
        "Compare independent statement and ledger at the same cutoff after explicitly reconciled timing items.",
        {"balance_comparable":B,"statement_balance":S,"reconciled_ledger_balance":S,"tolerance":N,"currency":C},
        lambda f,t:when(f["balance_comparable"],abs(f["statement_balance"]-f["reconciled_ledger_balance"])>f["tolerance"]),("statement_balance","reconciled_ledger_balance"))
    add("ops_duplicate_bank_transaction","accounting","bank_transaction_group","Bank transaction imported more than once",
        "Review distinct active ledger entries tied to a single exclusive bank transaction identifier.",
        {"exclusive_transaction":B,"active_entry_ids":D},
        lambda f,t:when(f["exclusive_transaction"],len(f["active_entry_ids"])>1))
    # Procurement and supplier controls.
    add("ops_po_delivery_overdue","supply","purchase_delivery","Required supplier delivery quantity overdue",
        "Check the ordered quantity, received quantity and confirmed supplier delivery deadline.",
        {"delivery_required":B,"ordered_qty":N,"received_qty":N,"delivery_due":T},
        lambda f,t:when(f["delivery_required"],delayed(f["received_qty"]<f["ordered_qty"],f["delivery_due"],t)),("ordered_qty","received_qty"))
    add("ops_po_overreceipt","supply","purchase_receipt","Received quantity exceeds approved purchase order quantity",
        "Reconcile approved quantity and actual receipt, including explicit over-receipt allowance.",
        {"receipt_comparable":B,"approved_qty":N,"received_qty":N,"allowed_extra":N},
        lambda f,t:when(f["receipt_comparable"],f["received_qty"]>f["approved_qty"]+f["allowed_extra"]),("approved_qty","received_qty"))
    add("ops_supplier_credit_overdue","supply","supplier_credit","Expected supplier credit remains outstanding after deadline",
        "Compare accepted vendor return credit entitlement and actual allocated vendor credit.",
        {"credit_required":B,"expected_credit":N,"applied_credit":N,"credit_due":T,"currency":C},
        lambda f,t:when(f["credit_required"],delayed(f["applied_credit"]<f["expected_credit"],f["credit_due"],t)),("expected_credit","applied_credit"))
    add("ops_purchase_below_moq","supply","purchase_moq","Committed purchase below supplier minimum order quantity",
        "Check the supplier's agreed minimum quantity and committed order unit before requesting any revision.",
        {"moq_applies":B,"minimum_qty":N,"ordered_qty":N},
        lambda f,t:when(f["moq_applies"],f["ordered_qty"]<f["minimum_qty"]),("minimum_qty","ordered_qty"))
    add("ops_purchase_budget_exceeded","supply","purchase_budget","Committed procurement spend exceeds approved budget",
        "Reconcile committed spend against the explicit approved budget for the same period and currency.",
        {"budget_comparable":B,"budget":N,"committed_spend":N,"currency":C},
        lambda f,t:when(f["budget_comparable"],f["committed_spend"]>f["budget"]),("budget","committed_spend"))
    # Controls: evidence-based compliance checks, not a generic fraud classifier.
    add("ops_supplier_bank_unverified","controls","vendor_bank_change","Changed supplier bank details used without required verification",
        "Compare the exact destination version with out-of-band verification evidence before escalating.",
        {"verification_required":B,"changed_destination_used":B,"destination_verified":B},
        lambda f,t:when(f["verification_required"],f["changed_destination_used"] and not f["destination_verified"]),("changed_destination_used","destination_verified"))
    add("ops_self_approval","controls","approval_separation","Request approved by the same actor despite separation requirement",
        "Compare opaque requester and approver actor identifiers under the applicable separation-of-duties policy.",
        {"separation_required":B,"requester_ids":D,"approver_ids":D},
        lambda f,t:when(f["separation_required"] and bool(f["requester_ids"]) and bool(f["approver_ids"]),bool(set(f["requester_ids"]) & set(f["approver_ids"]))),("requester_ids","approver_ids"))
    add("ops_approval_amount_exceeded","controls","approval_amount","Executed amount exceeds documented approval ceiling",
        "Compare approved amount and committed execution for the same scope and currency.",
        {"approval_comparable":B,"approved_amount":N,"executed_amount":N,"currency":C},
        lambda f,t:when(f["approval_comparable"],f["executed_amount"]>f["approved_amount"]),("approved_amount","executed_amount"))
    add("ops_approval_expired_at_execution","controls","approval_expiry","Operation executed after its required approval expired",
        "Verify the approval validity cutoff and actual execution timestamp; require fresh authorization for further action.",
        {"validity_required":B,"approval_expires":T,"executed_at":T},
        lambda f,t:when(f["validity_required"] and f["executed_at"]>0,f["executed_at"]>=f["approval_expires"]),("approval_expires","executed_at"))
    add("ops_restricted_listing_active","controls","listing_hold","Listing remains active despite explicit publication hold",
        "Check the authoritative restriction or hold decision and current channel listing state.",
        {"publication_prohibited":B,"listing_active":B},
        lambda f,t:f["publication_prohibited"] and f["listing_active"],("publication_prohibited","listing_active"))
    # Data/workflow controls: scoped, measured evidence rather than generic AI judgment.
    add("ops_batch_count_mismatch","workflow","batch_reconcile","Completed batch accepted count differs from source manifest",
        "Compare the trusted complete source manifest with unique successfully committed target records.",
        {"manifest_comparable":B,"source_count":N,"committed_count":N},
        lambda f,t:when(f["manifest_comparable"],f["source_count"]!=f["committed_count"]),("source_count","committed_count"))
    add("ops_duplicate_execution","workflow","execution_group","Multiple successful executions for an exclusive business request",
        "Compare distinct successful execution IDs for the same idempotency scope; exclude intentional repeats.",
        {"exclusive_execution":B,"successful_execution_ids":D},
        lambda f,t:when(f["exclusive_execution"],len(f["successful_execution_ids"])>1))
    add("ops_dead_letter_overdue","workflow","dead_letter","Required failed-record review overdue",
        "Review the observed unreviewed dead-letter item and triage deadline before a controlled retry.",
        {"review_required":B,"reviewed":B,"review_due":T},
        lambda f,t:when(f["review_required"],delayed(not f["reviewed"],f["review_due"],t)))
