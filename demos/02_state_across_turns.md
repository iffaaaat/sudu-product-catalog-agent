**User:** find FST-HB-M12X50

> 🔧 `search_products(query='FST-HB-M12X50')`

> ↩️ `search_products` → `{"status": "auto_selected", "query": "FST-HB-M12X50", "product": {"id": "P-0001", "name": "Hex Bolt M12 x 50mm", "code": "FST-HB-M12X50", "confidence": 1.268}, "note": null}`

**Agent:** I found the product: **Hex Bolt M12 x 50mm** (Code: FST-HB-M12X50). Would you like to add it to your shortlist? If so, please specify the quantity.

---

**User:** add 5 of them

> 🔧 `add_to_shortlist(product_id='P-0001', quantity=5)`

> ↩️ `add_to_shortlist` → `{"status": "added", "product_id": "P-0001", "name": "Hex Bolt M12 x 50mm", "added": 5, "quantity_in_shortlist": 5, "warnings": null}`

**Agent:** I've added **5 Hex Bolt M12 x 50mm** (Code: FST-HB-M12X50) to your shortlist.

---

**User:** I also need armoured cable 6mm

> 🔧 `search_products(query='armoured cable 6mm')`

> ↩️ `search_products` → `{"status": "auto_selected", "query": "armoured cable 6mm", "product": {"id": "P-0022", "name": "Armoured Cable 6.0mm", "code": "CBL-ARM-60", "confidence": 1.502}, "note": null}`

**Agent:** I found the product: **Armoured Cable 6.0mm** (Code: CBL-ARM-60). Would you like to add it to your shortlist? If so, please specify the quantity.

---

**User:** add 20 metres

> 🔧 `add_to_shortlist(product_id='P-0022', quantity=20)`

> ↩️ `add_to_shortlist` → `{"status": "added", "product_id": "P-0022", "name": "Armoured Cable 6.0mm", "added": 20, "quantity_in_shortlist": 20, "warnings": null}`

**Agent:** I've added **20 metres of Armoured Cable 6.0mm** to your shortlist.

---

**User:** add 3 more hex bolts

> 🔧 `add_to_shortlist(product_id='P-0001', quantity=3)`

> ↩️ `add_to_shortlist` → `{"status": "added", "product_id": "P-0001", "name": "Hex Bolt M12 x 50mm", "added": 3, "quantity_in_shortlist": 8, "warnings": null}`

**Agent:** I've added **3 more Hex Bolt M12 x 50mm**, bringing the total to **8** in your shortlist.

---

**User:** show my shortlist

> 🔧 `get_shortlist()`

> ↩️ `get_shortlist` → `{"status": "ok", "items": [{"id": "P-0001", "name": "Hex Bolt M12 x 50mm", "quantity": 8, "uom": "PCS", "unit_price": 1.85, "line_total": 14.8}, {"id": "P-0022", "name": "Armoured Cable 6.0mm", "quantity": 20, "uom": "MTR", "unit_price": 9.4, "line_total": 188.0}], "item_count": 2, "total": 202.8, "currency": "MYR", "note": null}`

**Agent:** Here's your shortlist:

1. **Hex Bolt M12 x 50mm**
   - Quantity: 8 PCS
   - Unit Price: MYR 1.85
   - Line Total: MYR 14.80

2. **Armoured Cable 6.0mm**
   - Quantity: 20 MTR
   - Unit Price: MYR 9.40
   - Line Total: MYR 188.00

**Total: MYR 202.80**

---

_12 model calls · 14326 input / 393 output tokens · median model latency 730 ms_
