"""AegisOps Connected Demo Site — a realistic 6-endpoint FastAPI storefront.

3 seeded runtime bugs that only appear on specific requests (no failing unit
tests yet — Flow A writes a regression test under tests/aegis_regressions/):
  Bug 1 (/orders): note.strip() crashes with AttributeError when note is None
  Bug 2 (/discounts/apply): division by zero when min_spend == 0
  Bug 3 (/inventory/{sku}): KeyError -> 500 when sku is unknown instead of 404
"""

from __future__ import annotations

from typing import Optional
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

app = FastAPI(title="ShopPulse Demo Site", version="0.1.0")

INVENTORY: dict[str, dict] = {
    "SKU-100": {"name": "Mechanical Keyboard", "price": 120.0, "stock": 14, "image": "⌨️", "desc": "Premium mechanical switches with RGB backlight"},
    "SKU-200": {"name": "USB-C Hub", "price": 45.0, "stock": 30, "image": "🔌", "desc": "7-in-1 hub with HDMI, USB-A, SD card reader"},
    "SKU-300": {"name": "Desk Mat", "price": 25.0, "stock": 0, "image": "🖱️", "desc": "Large extended mouse pad with stitched edges"},
    "SKU-400": {"name": "Webcam 4K", "price": 89.0, "stock": 8, "image": "📷", "desc": "Ultra HD webcam with auto-focus and noise reduction"},
    "SKU-500": {"name": "Monitor Stand", "price": 55.0, "stock": 12, "image": "🖥️", "desc": "Adjustable height with cable management"},
    "SKU-600": {"name": "LED Strip", "price": 29.0, "stock": 45, "image": "💡", "desc": "Smart RGB LED strip with app control"},
}
ORDERS: list[dict] = []
CART: list[dict] = []
BUGS_ENABLED: dict[str, bool] = {"bug1": False, "bug2": False, "bug3": False}


class OrderIn(BaseModel):
    sku: str
    qty: int = Field(gt=0)
    note: Optional[str] = None


class DiscountIn(BaseModel):
    amount: float = Field(gt=0)
    min_spend: float = Field(ge=0)
    pct: float = Field(ge=0, le=100)


def get_home_html():
    """Generate the shop homepage HTML."""
    products_html = ""
    for sku, item in INVENTORY.items():
        stock_status = f"<span style='color:#22c55e'>✓ In Stock ({item['stock']})</span>" if item['stock'] > 0 else "<span style='color:#ef4444'>✗ Out of Stock</span>"
        products_html += f"""
        <div class="product-card" data-sku="{sku}">
            <div class="product-image">{item['image']}</div>
            <h3>{item['name']}</h3>
            <p class="desc">{item['desc']}</p>
            <div class="price">${item['price']:.2f}</div>
            <div class="stock">{stock_status}</div>
            <button class="btn-add" onclick="addToCart('{sku}')" {'disabled' if item['stock'] == 0 else ''}>Add to Cart</button>
        </div>
        """
    
    bug_indicators = ""
    for bug_name, enabled in BUGS_ENABLED.items():
        status = "🔴 ACTIVE" if enabled else "🟢 SAFE"
        bug_indicators += f'<span class="bug-indicator" id="{bug_name}-status">{bug_name}: {status}</span>'
    
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <title>ShopPulse - Demo Storefront</title>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            * {{ box-sizing: border-box; margin: 0; padding: 0; }}
            body {{ 
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
                background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
                color: #e2e8f0;
                min-height: 100vh;
            }}
            .header {{ 
                background: rgba(15, 23, 42, 0.95);
                backdrop-filter: blur(10px);
                padding: 1rem 2rem;
                border-bottom: 1px solid #334155;
                position: sticky;
                top: 0;
                z-index: 100;
            }}
            .header-content {{ max-width: 1200px; margin: 0 auto; display: flex; justify-content: space-between; align-items: center; }}
            .logo {{ font-size: 1.5rem; font-weight: bold; color: #38bdf8; }}
            .cart-btn {{ 
                background: #38bdf8; 
                color: #0f172a; 
                border: none; 
                padding: 0.5rem 1rem; 
                border-radius: 8px; 
                cursor: pointer;
                font-weight: 600;
            }}
            .container {{ max-width: 1200px; margin: 0 auto; padding: 2rem; }}
            .hero {{ text-align: center; padding: 3rem 0; }}
            .hero h1 {{ font-size: 2.5rem; margin-bottom: 1rem; background: linear-gradient(90deg, #38bdf8, #818cf8); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }}
            .hero p {{ color: #94a3b8; font-size: 1.1rem; }}
            .bug-panel {{ 
                background: rgba(30, 41, 59, 0.8); 
                border: 1px solid #475569; 
                border-radius: 12px; 
                padding: 1.5rem; 
                margin: 2rem 0;
            }}
            .bug-panel h3 {{ color: #f87171; margin-bottom: 1rem; }}
            .bug-indicators {{ display: flex; gap: 1rem; flex-wrap: wrap; margin-bottom: 1rem; }}
            .bug-indicator {{ 
                background: rgba(71, 85, 105, 0.5); 
                padding: 0.5rem 1rem; 
                border-radius: 20px; 
                font-size: 0.85rem;
            }}
            .bug-btn {{ 
                background: #ef4444; 
                color: white; 
                border: none; 
                padding: 0.75rem 1.5rem; 
                border-radius: 8px; 
                cursor: pointer;
                margin-right: 0.5rem;
                margin-bottom: 0.5rem;
                font-weight: 500;
            }}
            .bug-btn:hover {{ background: #dc2626; }}
            .bug-btn.active {{ background: #22c55e; }}
            .products-grid {{ 
                display: grid; 
                grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); 
                gap: 1.5rem; 
                margin-top: 2rem;
            }}
            .product-card {{ 
                background: rgba(30, 41, 59, 0.8); 
                border: 1px solid #334155; 
                border-radius: 16px; 
                padding: 1.5rem;
                transition: transform 0.2s, box-shadow 0.2s;
            }}
            .product-card:hover {{ transform: translateY(-4px); box-shadow: 0 20px 40px rgba(0,0,0,0.3); }}
            .product-image {{ font-size: 4rem; text-align: center; margin-bottom: 1rem; }}
            .product-card h3 {{ color: #f1f5f9; margin-bottom: 0.5rem; }}
            .desc {{ color: #94a3b8; font-size: 0.9rem; margin-bottom: 1rem; }}
            .price {{ font-size: 1.5rem; font-weight: bold; color: #38bdf8; margin-bottom: 0.5rem; }}
            .stock {{ font-size: 0.9rem; margin-bottom: 1rem; }}
            .btn-add {{ 
                width: 100%; 
                background: #22c55e; 
                color: white; 
                border: none; 
                padding: 0.75rem; 
                border-radius: 8px; 
                cursor: pointer;
                font-weight: 600;
                font-size: 1rem;
            }}
            .btn-add:hover:not(:disabled) {{ background: #16a34a; }}
            .btn-add:disabled {{ background: #475569; cursor: not-allowed; }}
            .error-banner {{ 
                display: none;
                background: linear-gradient(90deg, #ef4444, #dc2626); 
                color: white; 
                padding: 1rem 2rem; 
                text-align: center;
                position: fixed;
                top: 0;
                left: 0;
                right: 0;
                z-index: 200;
            }}
            .error-banner.show {{ display: block; }}
            .error-banner h2 {{ margin-bottom: 0.5rem; }}
            .error-banner pre {{ 
                background: rgba(0,0,0,0.3); 
                padding: 1rem; 
                border-radius: 8px; 
                text-align: left;
                max-width: 800px;
                margin: 1rem auto;
                overflow-x: auto;
            }}
            .cart-modal {{ 
                display: none;
                position: fixed;
                top: 0;
                left: 0;
                right: 0;
                bottom: 0;
                background: rgba(0,0,0,0.8);
                z-index: 300;
                justify-content: center;
                align-items: center;
            }}
            .cart-modal.show {{ display: flex; }}
            .cart-content {{ 
                background: #1e293b; 
                border-radius: 16px; 
                padding: 2rem;
                max-width: 500px;
                width: 90%;
                max-height: 80vh;
                overflow-y: auto;
            }}
            .cart-item {{ 
                display: flex; 
                justify-content: space-between; 
                align-items: center;
                padding: 1rem 0;
                border-bottom: 1px solid #334155;
            }}
            .checkout-btn {{ 
                width: 100%; 
                background: #38bdf8; 
                color: #0f172a; 
                border: none; 
                padding: 1rem; 
                border-radius: 8px; 
                cursor: pointer;
                font-weight: bold;
                font-size: 1.1rem;
                margin-top: 1rem;
            }}
            .close-btn {{ 
                background: transparent; 
                border: 1px solid #475569; 
                color: #94a3b8; 
                padding: 0.5rem 1rem; 
                border-radius: 8px; 
                cursor: pointer;
                float: right;
            }}
            .toast {{ 
                position: fixed;
                bottom: 2rem;
                right: 2rem;
                background: #22c55e;
                color: white;
                padding: 1rem 1.5rem;
                border-radius: 8px;
                transform: translateX(400px);
                transition: transform 0.3s;
                z-index: 400;
            }}
            .toast.show {{ transform: translateX(0); }}
        </style>
    </head>
    <body>
        <div class="error-banner" id="error-banner">
            <h2>🚨 Application Error</h2>
            <p>The application encountered an error. AegisOps is investigating...</p>
            <pre id="error-details"></pre>
        </div>
        
        <div class="header">
            <div class="header-content">
                <div class="logo">🛡️ ShopPulse</div>
                <button class="cart-btn" onclick="showCart()">🛒 Cart (<span id="cart-count">0</span>)</button>
            </div>
        </div>
        
        <div class="container">
            <div class="hero">
                <h1>Welcome to ShopPulse</h1>
                <p>A live FastAPI storefront watched by AegisOps Connected App Mode</p>
            </div>
            
            <div class="bug-panel">
                <h3>🐛 Bug Injection Panel (for demo)</h3>
                <div class="bug-indicators">
                    {bug_indicators}
                </div>
                <p style="color:#94a3b8; margin-bottom:1rem; font-size:0.9rem;">
                    Click buttons below to inject bugs. Then try to use the shop to trigger errors.
                </p>
                <button class="bug-btn" id="btn-bug1" onclick="toggleBug('bug1')">Bug 1: Broken Order Note</button>
                <button class="bug-btn" id="btn-bug2" onclick="toggleBug('bug2')">Bug 2: Discount Division by Zero</button>
                <button class="bug-btn" id="btn-bug3" onclick="toggleBug('bug3')">Bug 3: Missing Inventory Key</button>
            </div>
            
            <h2 style="margin-top: 2rem; color: #38bdf8;">📦 Products</h2>
            <div class="products-grid">
                {products_html}
            </div>
        </div>
        
        <div class="cart-modal" id="cart-modal">
            <div class="cart-content">
                <button class="close-btn" onclick="hideCart()">✕ Close</button>
                <h2 style="margin-bottom: 1.5rem;">🛒 Shopping Cart</h2>
                <div id="cart-items">
                    <p style="color: #94a3b8; text-align: center;">Your cart is empty</p>
                </div>
                <div id="cart-actions" style="display:none;">
                    <div style="display:flex; justify-content:space-between; margin:1rem 0; padding-top:1rem; border-top:1px solid #334155;">
                        <span>Total:</span>
                        <span id="cart-total" style="font-weight:bold; color:#38bdf8;">$0.00</span>
                    </div>
                    <button class="checkout-btn" onclick="checkout()">Proceed to Checkout</button>
                </div>
            </div>
        </div>
        
        <div class="toast" id="toast">✓ Added to cart!</div>
        
        <script>
            let cart = [];
            let bugs = {{bug1: false, bug2: false, bug3: false}};
            
            function addToCart(sku) {{
                fetch('/cart/add', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{sku: sku, qty: 1}})
                }})
                .then(r => r.json())
                .then(data => {{
                    if (data.error) {{
                        showError(data.error, data.traceback || '');
                    }} else {{
                        cart = data.cart;
                        updateCartUI();
                        showToast('✓ Added to cart!');
                    }}
                }})
                .catch(err => showError('Network error', err.message));
            }}
            
            function updateCartUI() {{
                document.getElementById('cart-count').textContent = cart.length;
                const itemsDiv = document.getElementById('cart-items');
                const actionsDiv = document.getElementById('cart-actions');
                
                if (cart.length === 0) {{
                    itemsDiv.innerHTML = '<p style="color: #94a3b8; text-align: center;">Your cart is empty</p>';
                    actionsDiv.style.display = 'none';
                }} else {{
                    let total = 0;
                    itemsDiv.innerHTML = cart.map((item, i) => {{
                        total += item.price * item.qty;
                        return `<div class="cart-item">
                            <span>{{item.name}} × {{item.qty}}</span>
                            <span style="color:#38bdf8">${{(item.price * item.qty).toFixed(2)}}</span>
                        </div>`;
                    }}).join('');
                    document.getElementById('cart-total').textContent = '$' + total.toFixed(2);
                    actionsDiv.style.display = 'block';
                }}
            }}
            
            function showCart() {{
                document.getElementById('cart-modal').classList.add('show');
            }}
            
            function hideCart() {{
                document.getElementById('cart-modal').classList.remove('show');
            }}
            
            function checkout() {{
                const note = bugs.bug1 ? null : "Please gift wrap";
                fetch('/orders', {{
                    method: 'POST',
                    headers: {{'Content-Type': 'application/json'}},
                    body: JSON.stringify({{sku: cart[0]?.sku || 'SKU-100', qty: 1, note: note}})
                }})
                .then(async r => {{
                    if (!r.ok) {{
                        const text = await r.text();
                        throw new Error(text);
                    }}
                    return r.json();
                }})
                .then(data => {{
                    if (data.error) {{
                        showError(data.error, data.traceback || '');
                    }} else {{
                        showToast('✓ Order placed! Order #' + data.id);
                        cart = [];
                        updateCartUI();
                        hideCart();
                    }}
                }})
                .catch(err => {{
                    showError('Order failed', err.message);
                }});
            }}
            
            function toggleBug(bugName) {{
                fetch('/bugs/' + bugName, {{method: 'POST'}})
                .then(r => r.json())
                .then(data => {{
                    bugs = data.bugs;
                    updateBugUI();
                }});
            }}
            
            function updateBugUI() {{
                for (let bug in bugs) {{
                    const btn = document.getElementById('btn-' + bug);
                    const status = document.getElementById(bug + '-status');
                    if (bugs[bug]) {{
                        btn.classList.add('active');
                        btn.textContent = btn.textContent.replace('Inject', 'Fix');
                        status.innerHTML = status.innerHTML.replace('SAFE', 'ACTIVE').replace('🟢', '🔴');
                    }} else {{
                        btn.classList.remove('active');
                        btn.textContent = btn.textContent.replace('Fix', 'Inject');
                        status.innerHTML = status.innerHTML.replace('ACTIVE', 'SAFE').replace('🔴', '🟢');
                    }}
                }}
            }}
            
            function showError(title, details) {{
                document.getElementById('error-banner').classList.add('show');
                document.getElementById('error-details').textContent = title + '\\n' + details;
                setTimeout(() => hideError(), 10000);
            }}
            
            function hideError() {{
                document.getElementById('error-banner').classList.remove('show');
            }}
            
            function showToast(msg) {{
                const toast = document.getElementById('toast');
                toast.textContent = msg;
                toast.classList.add('show');
                setTimeout(() => toast.classList.remove('show'), 3000);
            }}
            
            // Close modal on outside click
            document.getElementById('cart-modal').addEventListener('click', function(e) {{
                if (e.target === this) hideCart();
            }});
        </script>
    </body>
    </html>
    """


@app.get("/", response_class=HTMLResponse)
async def home():
    return get_home_html()


@app.get("/health")
async def health():
    return {"status": "ok", "service": "shoppulse-demo"}


@app.get("/catalog")
async def list_catalog():
    return {"items": [{"sku": k, **v} for k, v in INVENTORY.items()]}


@app.post("/cart/add")
async def add_to_cart(request: Request):
    data = await request.json()
    sku = data.get("sku")
    qty = data.get("qty", 1)
    
    if BUGS_ENABLED["bug3"] and sku == "UNKNOWN":
        # Trigger Bug 3: KeyError on unknown SKU
        item = INVENTORY[sku]  # This will raise KeyError
    
    if sku not in INVENTORY:
        if BUGS_ENABLED["bug3"]:
            raise HTTPException(status_code=500, detail=f"KeyError: '{sku}'")
        raise HTTPException(status_code=404, detail="Product not found")
    
    item = INVENTORY[sku]
    if item["stock"] < qty:
        raise HTTPException(status_code=400, detail="Insufficient stock")
    
    CART.append({"sku": sku, "name": item["name"], "price": item["price"], "qty": qty})
    return {"cart": CART}


@app.get("/cart")
async def get_cart():
    return {"cart": CART}


@app.post("/cart/clear")
async def clear_cart():
    CART.clear()
    return {"cart": CART}


@app.post("/bugs/{bug_name}")
async def toggle_bug(bug_name: str):
    if bug_name in BUGS_ENABLED:
        BUGS_ENABLED[bug_name] = not BUGS_ENABLED[bug_name]
    return {"bugs": BUGS_ENABLED}


@app.get("/inventory/{sku}")
async def get_inventory(sku: str):
    # BUG 3: raises unhandled KeyError (500) on unknown SKU instead of 404
    item = INVENTORY[sku]
    return {"sku": sku, **item}


@app.post("/orders")
async def create_order(order: OrderIn):
    if order.sku not in INVENTORY:
        raise HTTPException(status_code=404, detail="Unknown SKU")
    # BUG 1: order.note can be None, calling .strip() raises AttributeError (500)
    if BUGS_ENABLED["bug1"]:
        # Force the bug - note will be None from frontend when bug is active
        clean_note = order.note.strip()  # This crashes when note is None
    else:
        clean_note = order.note.strip() if order.note else ""
    rec = {"id": len(ORDERS) + 1, "sku": order.sku, "qty": order.qty, "note": clean_note}
    ORDERS.append(rec)
    return rec


@app.post("/discounts/apply")
async def apply_discount(body: DiscountIn):
    # BUG 2: ZeroDivisionError when min_spend == 0
    if BUGS_ENABLED["bug2"]:
        ratio = body.amount / body.min_spend  # This crashes when min_spend is 0
    else:
        ratio = body.amount / body.min_spend if body.min_spend > 0 else float('inf')
    discount = round(body.amount * (body.pct / 100.0), 2) if ratio >= 1.0 else 0.0
    return {"final_amount": round(body.amount - discount, 2), "discount": discount}
