from pathlib import Path

ROOT = Path("TrivandrumPorkPOS-Android/app/src/main/java/com/trivandrumpork/pos")
DATA = ROOT / "data" / "PosDatabase.kt"
MAIN = ROOT / "MainActivity.kt"
GRADLE = Path("TrivandrumPorkPOS-Android/app/build.gradle.kts")


def once(source, old, new, label):
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected exactly one match, found {count}")
    return source.replace(old, new, 1)


def replace_exact(source, old, new, expected, label):
    count = source.count(old)
    if count != expected:
        raise SystemExit(f"{label}: expected {expected} matches, found {count}")
    return source.replace(old, new)


# Persist a reversible bill cancellation flag without deleting the original sale.
database = DATA.read_text()
database = once(
    database,
    """    val loyaltyPointsBalance: Int = 0
) {""",
    """    val loyaltyPointsBalance: Int = 0,
    val isCancelled: Boolean = false
) {""",
    "bill cancellation model field"
)

database = once(
    database,
    r'''            loyalty_points_balance INTEGER NOT NULL DEFAULT 0
        )""".trimIndent())''',
    r'''            loyalty_points_balance INTEGER NOT NULL DEFAULT 0,
            is_cancelled INTEGER NOT NULL DEFAULT 0
        )""".trimIndent())''',
    "create cancellation column for new installs"
)

database = once(
    database,
    """            db.execSQL("ALTER TABLE bills ADD COLUMN loyalty_points_balance INTEGER NOT NULL DEFAULT 0")
        }
    }""",
    """            db.execSQL("ALTER TABLE bills ADD COLUMN loyalty_points_balance INTEGER NOT NULL DEFAULT 0")
        }
        if (oldVersion < 4) {
            db.execSQL("ALTER TABLE bills ADD COLUMN is_cancelled INTEGER NOT NULL DEFAULT 0")
        }
    }""",
    "v4 bill cancellation database migration"
)

database = replace_exact(
    database,
    """loyaltyPointsBalance = c.getInt(c.getColumnIndexOrThrow("loyalty_points_balance"))""",
    """loyaltyPointsBalance = c.getInt(c.getColumnIndexOrThrow("loyalty_points_balance")),
                    isCancelled = c.getInt(c.getColumnIndexOrThrow("is_cancelled")) == 1""",
    2,
    "read cancellation state in bill history and bill details"
)

database = once(
    database,
    """queryBills("created_at>=? AND created_at<=?", arrayOf(fromMillis.toString(), toMillis.toString()), "created_at ASC", null)""",
    """queryBills("created_at>=? AND created_at<=? AND is_cancelled=0", arrayOf(fromMillis.toString(), toMillis.toString()), "created_at ASC", null)""",
    "exclude cancelled bills from Excel sales reports"
)

database = once(
    database,
    """    fun getSales(fromMillis: Long): Pair<Int, Int> {
        readableDatabase.rawQuery("SELECT COALESCE(SUM(total),0), COUNT(*) FROM bills WHERE created_at>=?", arrayOf(fromMillis.toString())).use { c ->""",
    """    fun setBillCancelled(id: Long, cancelled: Boolean) {
        val values = ContentValues().apply {
            put("is_cancelled", if (cancelled) 1 else 0)
        }
        writableDatabase.update("bills", values, "id=?", arrayOf(id.toString()))
    }

    fun getSales(fromMillis: Long): Pair<Int, Int> {
        readableDatabase.rawQuery("SELECT COALESCE(SUM(total),0), COUNT(*) FROM bills WHERE created_at>=? AND is_cancelled=0", arrayOf(fromMillis.toString())).use { c ->""",
    "cancellation update and sales summary exclusion"
)

database = once(database, "private const val DB_VERSION = 3", "private const val DB_VERSION = 4", "database schema version")
DATA.write_text(database)


# Compose lifecycle observer: show the invoice-image step after returning from WhatsApp.
main = MAIN.read_text()
main = once(
    main,
    "import androidx.compose.runtime.Composable\n",
    "import androidx.compose.runtime.Composable\nimport androidx.compose.runtime.DisposableEffect\nimport androidx.compose.runtime.onDispose\n",
    "Compose lifecycle imports"
)
main = once(
    main,
    "import androidx.compose.ui.platform.LocalConfiguration\n",
    "import androidx.compose.ui.platform.LocalConfiguration\nimport androidx.lifecycle.Lifecycle\nimport androidx.lifecycle.LifecycleEventObserver\nimport androidx.lifecycle.compose.LocalLifecycleOwner\n",
    "Android lifecycle imports"
)

main = once(
    main,
    """    var pendingKitchenAfterBillShare by remember { mutableStateOf<Bill?>(null) }
""",
    """    var pendingKitchenAfterBillShare by remember { mutableStateOf<Bill?>(null) }
    var pendingInvoiceImagePrompt by remember { mutableStateOf<Bill?>(null) }
    var awaitingWhatsAppReturn by remember { mutableStateOf<Bill?>(null) }
""",
    "sequential WhatsApp invoice state"
)

lifecycle_block = """    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                val readyBill = awaitingWhatsAppReturn
                if (readyBill != null) {
                    awaitingWhatsAppReturn = null
                    pendingInvoiceImagePrompt = readyBill
                }
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

"""
main = once(main, "    fun refresh() {\n", lifecycle_block + "    fun refresh() {\n", "return-from-WhatsApp observer")

start = main.find("    fun shareBill(bill: Bill) {")
end = main.find("    fun shareKitchenOrder(bill: Bill) {", start)
if start < 0 or end < 0 or end <= start:
    raise SystemExit("Could not locate customer and kitchen share callbacks.")

callbacks = """    fun shareBill(bill: Bill) {
        pendingBillShare = bill
    }

    fun shareBillImage(bill: Bill) {
        try {
            val imageFile = InvoiceImageGenerator(context).generate(bill, settings)
            shareInvoiceImage(context, imageFile, bill, settings)
        } catch (e: Exception) {
            Toast.makeText(
                context,
                "Could not create invoice image: " + (e.localizedMessage ?: "Unknown error"),
                Toast.LENGTH_LONG
            ).show()
        }
    }

    fun finishBillShare() {
        pendingBillShare = null
        pendingInvoiceImagePrompt = null
        awaitingWhatsAppReturn = null
        pendingKitchenAfterBillShare?.let { pendingKitchenBill = it }
        pendingKitchenAfterBillShare = null
    }

    fun sendCustomerBillText(bill: Bill) {
        pendingBillShare = null
        awaitingWhatsAppReturn = bill
        if (!sendBillDetailsToWhatsApp(context, bill, settings)) {
            finishBillShare()
        }
    }

"""
main = main[:start] + callbacks + main[end:]

# Replace the route chooser with a deliberate text-first, image-second flow.
dialog_start = main.find("    pendingBillShare?.let { customerBill ->")
dialog_end = main.find("    pendingKitchenBill?.let { kitchenBill ->", dialog_start)
if dialog_start < 0 or dialog_end < 0 or dialog_end <= dialog_start:
    raise SystemExit("Could not locate the customer sharing dialogs.")

dialogs = """    pendingBillShare?.let { customerBill ->
        AlertDialog(
            onDismissRequest = { finishBillShare() },
            title = { Text("Send bill details to " + customerBill.customerName + "?") },
            text = {
                Text("First, send the bill details as a WhatsApp text message. When you return to the POS, you can share the invoice image as a second message.")
            },
            confirmButton = {
                TextButton(onClick = { sendCustomerBillText(customerBill) }) {
                    Text("Send Bill Details", color = Green, fontWeight = FontWeight.Bold)
                }
            },
            dismissButton = {
                TextButton(onClick = { finishBillShare() }) { Text("Cancel") }
            }
        )
    }

    pendingInvoiceImagePrompt?.let { customerBill ->
        AlertDialog(
            onDismissRequest = { finishBillShare() },
            title = { Text("Share invoice image too?") },
            text = {
                Text("Back from WhatsApp? Send the invoice image as the next message. The image is shared on its own, without repeating the bill text.")
            },
            confirmButton = {
                TextButton(onClick = {
                    pendingInvoiceImagePrompt = null
                    finishBillShare()
                    shareBillImage(customerBill)
                }) {
                    Text("Share Invoice Image", color = Green, fontWeight = FontWeight.Bold)
                }
            },
            dismissButton = {
                TextButton(onClick = { finishBillShare() }) { Text("Skip") }
            }
        )
    }

"""
main = main[:dialog_start] + dialogs + main[dialog_end:]

# Give each saved bill a reversible Cancel / Undo Cancel action.
bills_start = main.find("@Composable\nprivate fun BillsScreen(")
bills_end = main.find("\n@Composable\nprivate fun BillDetailsScreen(", bills_start)
if bills_start < 0 or bills_end < 0 or bills_end <= bills_start:
    raise SystemExit("Could not locate Saved Bills screen.")

bills_screen = """@Composable
private fun BillsScreen(
    bills: List<Bill>,
    onOpen: (Bill) -> Unit,
    onShare: (Bill) -> Unit,
    onSetCancelled: (Bill, Boolean) -> Unit
) {
    var cancelCandidate by remember { mutableStateOf<Bill?>(null) }

    if (bills.isEmpty()) {
        EmptyState("No bills yet", "Completed purchases will appear here")
        return
    }

    LazyColumn(Modifier.fillMaxSize().padding(12.dp), verticalArrangement = Arrangement.spacedBy(9.dp)) {
        item {
            Text("Saved Bills", fontSize = 22.sp, fontWeight = FontWeight.ExtraBold, modifier = Modifier.padding(vertical = 4.dp))
        }
        items(bills, key = { it.id }) { bill ->
            Card(
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(containerColor = Color.White),
                elevation = CardDefaults.cardElevation(2.dp)
            ) {
                Column {
                    Row(
                        Modifier.fillMaxWidth().clickable { onOpen(bill) }.padding(14.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Box(
                            Modifier.size(46.dp).clip(RoundedCornerShape(12.dp)).background(Cream),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(Icons.Filled.ReceiptLong, null, tint = Red, modifier = Modifier.size(25.dp))
                        }
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            Text(bill.billNo, fontWeight = FontWeight.ExtraBold, fontSize = 16.sp)
                            Text(bill.customerName, color = Muted, fontSize = 13.sp)
                            Text(formatDate(bill.createdAt), color = Muted, fontSize = 11.sp)
                        }
                        Column(horizontalAlignment = Alignment.End) {
                            Text(
                                rupees(bill.total),
                                color = if (bill.isCancelled) Muted else Red,
                                fontWeight = FontWeight.ExtraBold,
                                fontSize = 18.sp
                            )
                            if (!bill.isCancelled) {
                                IconButton(onClick = { onShare(bill) }, modifier = Modifier.size(34.dp)) {
                                    Icon(Icons.Filled.Share, "Share bill", tint = Green)
                                }
                            } else {
                                Text("CANCELLED", color = Red, fontSize = 10.sp, fontWeight = FontWeight.ExtraBold)
                            }
                        }
                    }
                    Row(
                        Modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, bottom = 7.dp),
                        horizontalArrangement = Arrangement.End,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        if (bill.isCancelled) {
                            TextButton(onClick = { onSetCancelled(bill, false) }) {
                                Text("Undo Cancel", color = Green, fontWeight = FontWeight.Bold)
                            }
                        } else {
                            TextButton(onClick = { cancelCandidate = bill }) {
                                Text("Cancel", color = Red, fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }
        }
    }

    cancelCandidate?.let { bill ->
        AlertDialog(
            onDismissRequest = { cancelCandidate = null },
            title = { Text("Cancel bill " + bill.billNo + "?") },
            text = {
                Text("The bill will remain saved. It will be excluded from sales totals and sales reports. You can restore it later with Undo Cancel.")
            },
            confirmButton = {
                TextButton(onClick = {
                    onSetCancelled(bill, true)
                    cancelCandidate = null
                }) {
                    Text("Cancel Bill", color = Red, fontWeight = FontWeight.Bold)
                }
            },
            dismissButton = {
                TextButton(onClick = { cancelCandidate = null }) { Text("Keep Bill") }
            }
        )
    }
}

"""
main = main[:bills_start] + bills_screen + main[bills_end:]

# Mark cancelled bills on their detail page and prevent sharing a cancelled invoice.
detail_start = main.find("@Composable\nprivate fun BillDetailsScreen(")
detail_end = main.find("\n@Composable\nprivate fun DetailLine(", detail_start)
if detail_start < 0 or detail_end < 0 or detail_end <= detail_start:
    raise SystemExit("Could not locate Bill Details screen.")
detail = main[detail_start:detail_end]
detail = once(
    detail,
    'Text("BILL / INVOICE", color = Red, fontWeight = FontWeight.ExtraBold, fontSize = 18.sp)',
    'Text("BILL / INVOICE", color = Red, fontWeight = FontWeight.ExtraBold, fontSize = 18.sp)\n                if (bill.isCancelled) Text("CANCELLED", color = Red, fontWeight = FontWeight.ExtraBold, fontSize = 14.sp)',
    "cancelled bill detail status"
)
share_button = """        Button(onClick = onShare, modifier = Modifier.fillMaxWidth().height(58.dp), colors = ButtonDefaults.buttonColors(containerColor = Green), shape = RoundedCornerShape(15.dp)) {
            Icon(Icons.Filled.Share, null); Spacer(Modifier.width(8.dp)); Text("Share Invoice Image", fontWeight = FontWeight.Bold, fontSize = 17.sp)
        }"""
share_button_new = """        if (!bill.isCancelled) {
            Button(onClick = onShare, modifier = Modifier.fillMaxWidth().height(58.dp), colors = ButtonDefaults.buttonColors(containerColor = Green), shape = RoundedCornerShape(15.dp)) {
                Icon(Icons.Filled.Share, null); Spacer(Modifier.width(8.dp)); Text("Share Invoice Image", fontWeight = FontWeight.Bold, fontSize = 17.sp)
            }
        } else {
            Text("This bill is cancelled. Undo the cancellation on the Saved Bills page to share it again.", color = Red, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
        }"""
detail = once(detail, share_button, share_button_new, "hide image sharing for cancelled bills")
main = main[:detail_start] + detail + main[detail_end:]

# Keep sales overview and spreadsheet reports limited to active bills.
sales_start = main.find("@Composable\nprivate fun SalesScreen(")
sales_end = main.find("\n@Composable\nprivate fun MetricCard(", sales_start)
if sales_start < 0 or sales_end < 0 or sales_end <= sales_start:
    raise SystemExit("Could not locate SalesScreen boundaries.")
sales_section = main[sales_start:sales_end]
if "val activeBills = bills.filter { !it.isCancelled }" not in sales_section:
    body_marker = ") {"
    body_start = sales_section.find(body_marker)
    if body_start < 0:
        raise SystemExit("Could not locate SalesScreen body.")
    line_end = sales_section.find("\n", body_start)
    if line_end < 0:
        raise SystemExit("Could not locate SalesScreen body line.")
    sales_section = sales_section[:line_end + 1] + "    val activeBills = bills.filter { !it.isCancelled }\n" + sales_section[line_end + 1:]
sales_section = once(
    sales_section,
    'if (bills.isEmpty()) Text("No sales recorded yet", color = Muted, modifier = Modifier.padding(vertical = 15.dp))',
    'if (activeBills.isEmpty()) Text("No sales recorded yet", color = Muted, modifier = Modifier.padding(vertical = 15.dp))',
    "exclude cancelled bills from empty sales state"
)
sales_section = once(
    sales_section,
    "else bills.take(8).forEach { bill ->",
    "else activeBills.take(8).forEach { bill ->",
    "exclude cancelled bills from recent sales"
)
main = main[:sales_start] + sales_section + main[sales_end:]

# Wire cancellation into the Bills tab and refresh the UI immediately.
main = once(
    main,
    """AppScreen.BILLS -> BillsScreen(bills = bills, onOpen = { bill -> selectedBill = bill; screen = AppScreen.BILL_DETAIL }, onShare = ::shareBill)""",
    """AppScreen.BILLS -> BillsScreen(
                        bills = bills,
                        onOpen = { bill -> selectedBill = bill; screen = AppScreen.BILL_DETAIL },
                        onShare = ::shareBill,
                        onSetCancelled = { bill, cancelled ->
                            db.setBillCancelled(bill.id, cancelled)
                            refresh()
                            Toast.makeText(
                                context,
                                if (cancelled) bill.billNo + " cancelled" else bill.billNo + " restored",
                                Toast.LENGTH_SHORT
                            ).show()
                        }
                    )""",
    "wire bill cancel and undo actions"
)
MAIN.write_text(main)


# The image step carries only the PNG attachment; the first WhatsApp message is text-only.
old_image_text = r'''val loyaltyNotice = if (bill.loyaltyPointsBalance >= 200) "\nCongratulations! You have reached 200 loyalty points. You can redeem 200 points at the counter." else ""
                  putExtra(
                      Intent.EXTRA_TEXT,
                      "Thank you for ordering from " + settings.businessName + "!\nBill: " + bill.billNo +
                          "\nTotal: " + rupees(bill.total) +
                          "\nLoyalty points earned: " + bill.loyaltyPointsEarned +
                          "\nYour loyalty points balance: " + bill.loyaltyPointsBalance + loyaltyNotice
                  )'''
main = MAIN.read_text()
main = once(main, old_image_text, "", "remove duplicate text from image sharing")
if "Intent.EXTRA_TEXT" in main:
    raise SystemExit("An invoice or kitchen image share still contains a text-message payload.")
MAIN.write_text(main)

# Make the Click-to-Chat launcher report whether WhatsApp actually opened.
main = once(
    main,
    "private fun sendBillDetailsToWhatsApp(context: Context, bill: Bill, settings: BusinessSettings) {",
    "private fun sendBillDetailsToWhatsApp(context: Context, bill: Bill, settings: BusinessSettings): Boolean {",
    "return WhatsApp text launch result"
)
main = once(
    main,
    """            Toast.LENGTH_LONG
        ).show()
        return
    }

    val message = buildWhatsAppBillMessage""",
    """            Toast.LENGTH_LONG
        ).show()
        return false
    }

    val message = buildWhatsAppBillMessage""",
    "invalid WhatsApp number returns false"
)
main = once(
    main,
    """            "Bill details are ready in the customer's WhatsApp chat. Tap Send in WhatsApp.",
            Toast.LENGTH_LONG
        ).show()
    }
}""",
    """            "Bill details are ready in the customer's WhatsApp chat. Tap Send in WhatsApp.",
            Toast.LENGTH_LONG
        ).show()
        return true
    }
    return false
}""",
    "WhatsApp launch success result"
)
MAIN.write_text(main)

# Increase the installable app version; no existing customer data is deleted.
gradle = GRADLE.read_text()
gradle = once(gradle, "versionCode = 8", "versionCode = 9", "Android version code")
gradle = once(gradle, 'versionName = "1.7.1"', 'versionName = "1.7.2"', "Android version name")
GRADLE.write_text(gradle)

# Fail CI before compilation if any requested behavior is missing.
db_source = DATA.read_text()
app_source = MAIN.read_text()
assert "is_cancelled INTEGER NOT NULL DEFAULT 0" in db_source
assert "setBillCancelled" in db_source
assert "is_cancelled=0" in db_source
assert "isCancelled" in app_source
assert "Undo Cancel" in app_source
assert "pendingInvoiceImagePrompt" in app_source
assert "awaitingWhatsAppReturn" in app_source
assert "Share Invoice Image" in app_source
assert "Intent.EXTRA_TEXT" not in app_source
assert 'versionName = "1.7.2"' in GRADLE.read_text()
print("v1.7.2 bill cancel/undo, active-sales filtering, and text-first/image-only WhatsApp follow-up applied.")
