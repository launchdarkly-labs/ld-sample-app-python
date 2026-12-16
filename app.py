# ToggleWear Mini: a small storefront that shows how to use LaunchDarkly
# feature flags and targeting from Python (this file) and from JavaScript
# in the browser (static/js/app.js).
#
# What to look for in this file:
#   1. Connecting to LaunchDarkly      -> "Connect to LaunchDarkly" below
#   2. Building a context              -> build_context()
#   3. Evaluating a flag for a context -> get_products()
#   4. Sending a custom event          -> add_to_cart()

import logging
import os
import sys

import ldclient
from dotenv import load_dotenv
from flask import Flask, request
from ldclient import Context
from ldclient.config import Config

# The port the site runs on.
PORT = 3000

# ---------------------------------------------------------------------------
# Sample data
# ---------------------------------------------------------------------------

# The people you can "shop as". Each one becomes a LaunchDarkly context.
# `role` and `tier` are the attributes the targeting rules look at.
#   role: "shopper", "beta" or "developer"
#   tier: "none", "gold" or "platinum"
# fmt: off
SHOPPERS = [
    {"key": "guest",          "name": "Guest",          "role": "shopper",   "tier": "none",     "anonymous": True},
    {"key": "alex-rivera",    "name": "Alex Rivera",    "role": "shopper",   "tier": "gold",     "anonymous": False},
    {"key": "diane-whitaker", "name": "Diane Whitaker", "role": "shopper",   "tier": "platinum", "anonymous": False},
    {"key": "megan-caldwell", "name": "Megan Caldwell", "role": "beta",      "tier": "none",     "anonymous": False},
    {"key": "chris-donovan",  "name": "Chris Donovan",  "role": "developer", "tier": "none",     "anonymous": False},
]

# `price` is in whole US dollars.
# `earlyAccess` means the product is part of the "early access drop".
PRODUCTS = [
    {"name": "ToggleWear Hoodie",  "price": 68, "image": "hoodie.webp",     "earlyAccess": True},
    {"name": "ToggleWear Tee",     "price": 34, "image": "tee.webp",        "earlyAccess": True},
    {"name": "Bucket Hat",         "price": 34, "image": "bucket-hat.webp", "earlyAccess": True},
    {"name": "Checkerboard Socks", "price": 18, "image": "socks.webp",      "earlyAccess": True},
    {"name": "ToggleWear Cap",     "price": 32, "image": "cap.webp",        "earlyAccess": False},
    {"name": "Enamel Mug Set",     "price": 28, "image": "mugs.webp",       "earlyAccess": False},
    {"name": "Sticker Pack",       "price": 12, "image": "stickers.webp",   "earlyAccess": False},
    {"name": "Canvas Tote",        "price": 24, "image": "tote.webp",       "earlyAccess": False},
]
# fmt: on

# ---------------------------------------------------------------------------
# LaunchDarkly
# ---------------------------------------------------------------------------



def read_key(name):
    """
    Reads a key from the environment. If the key is missing, this prints a
    message and stops the app.
    """
    if name not in os.environ:
        sys.exit(
            f"{name} is not set. Add it to the .env file, or set it as an environment variable."
        )
    return os.environ[name]


# Read LD_SDK_KEY and LD_CLIENT_KEY from a .env file, if there is one.
load_dotenv()
sdk_key = read_key("LD_SDK_KEY")
client_side_id = read_key("LD_CLIENT_KEY")

# Connect to LaunchDarkly. Create one client and share it for the life
# of the app. It keeps a streaming connection open, so flag changes
# arrive within moments and every evaluation uses the latest rules.
ldclient.set_config(Config(sdk_key))

# This waits up to 5 seconds for the first set of flag data.
client = ldclient.get()

if client.is_initialized():
    print("LaunchDarkly SDK successfully initialized!")
else:
    print(
        "LaunchDarkly SDK failed to initialize. Flags will use fallback values.",
        file=sys.stderr,
    )

# Note: the Python SDK can also tell you when a flag changes, with
# client.flag_tracker.add_listener(...). This app does not need it: the
# client always holds the latest flag data, so each request evaluates the
# current rules. The browser listens for changes instead
# (see static/js/app.js).


def build_context(shopper):
    """
    A context tells LaunchDarkly who a flag is being evaluated for.
    Targeting rules match on its attributes (here: `role` and `tier`).
    The browser builds the same context in static/js/app.js.
    """
    return (
        Context.builder(shopper["key"])
        .kind("user")
        .name(shopper["name"])
        .anonymous(shopper["anonymous"])
        .set("role", shopper["role"])
        .set("tier", shopper["tier"])
        .build()
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

# Everything that is not listed here is a plain file from the static folder.
app = Flask(__name__, static_folder="static", static_url_path="")


@app.route("/")
def get_page():
    return app.send_static_file("index.html")


@app.route("/api/config")
def get_config():
    """
    GET /api/config
    Gives the browser what it needs to start the JavaScript SDK.
    The client-side ID is safe to share with browsers. The SDK key is not.
    """
    return {"clientSideId": client_side_id, "shoppers": SHOPPERS}


def find_shopper():
    """Finds the shopper the browser asked for. Falls back to the guest."""
    shopper = SHOPPERS[0]
    for each in SHOPPERS:
        if each["key"] == request.args.get("shopper"):
            shopper = each
    return shopper


@app.route("/api/products")
def get_products():
    """
    GET /api/products?shopper=alex-rivera
    Evaluates the `memberPricing` flag in Python for the chosen shopper.
    """
    context = build_context(find_shopper())

    # Evaluate the flag. The last argument is the fallback value, used when
    # the flag does not exist or LaunchDarkly cannot be reached.
    #
    # variation() gives only the value. variation_detail() also gives the
    # reason for the value, such as which rule matched.
    detail = client.variation_detail("memberPricing", context, False)
    member_pricing = detail.value

    products = []
    for product in PRODUCTS:
        # Members get 15% off, rounded to the nearest dollar.
        member_price = None
        if member_pricing:
            member_price = round(product["price"] * 0.85)
        products.append({**product, "memberPrice": member_price})

    return {
        "memberPricing": member_pricing,
        "memberPricingReason": detail.reason,
        "products": products,
    }


@app.route("/api/cart", methods=["POST"])
def add_to_cart():
    """
    POST /api/cart?shopper=alex-rivera&product=Bucket%20Hat
    Sends a custom event to LaunchDarkly. Metrics count these events, so
    you can measure what a flag change does to your shoppers.
    """
    context = build_context(find_shopper())
    product = request.args.get("product", "")

    # "add-to-cart" is the event key. A metric in LaunchDarkly listens for
    # this key. The data is optional and can be any JSON.
    client.track("add-to-cart", context, data={"product": product})

    return {"event": "add-to-cart", "product": product}


# ---------------------------------------------------------------------------
# Start up
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Keep the output short: hide Flask's line for every request.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    print(f"ToggleWear Mini is running at http://localhost:{PORT}")
    app.run(host="0.0.0.0", port=PORT)

    # app.run() returns when you press Ctrl+C. Send any analytics events
    # that are still waiting, then disconnect.
    client.close()
    print("Service closed successfully")
