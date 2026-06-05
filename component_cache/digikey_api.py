import os
import requests
from typing import Dict, Optional, Any

# Load credentials from environment variables
CLIENT_ID = os.environ.get("DIGIKEY_CLIENT_ID")
CLIENT_SECRET = os.environ.get("DIGIKEY_CLIENT_SECRET")

# Cache token in memory
_token = None

def get_token() -> Optional[str]:
    global _token
    if _token:
        return _token
        
    url = "https://api.digikey.com/v1/oauth2/token"
    data = {
        "grant_type": "client_credentials",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET
    }
    
    try:
        resp = requests.post(url, data=data, timeout=5)
        if resp.status_code == 200:
            _token = resp.json().get("access_token")
            return _token
    except Exception as e:
        print(f"Error fetching DigiKey token: {e}")
    return None

def get_product_details(part_number: str) -> Dict[str, str]:
    """
    Fetches product details from DigiKey Sandbox API.
    Returns a dict with 'description' and 'manufacturer' if found.
    """
    if not part_number:
        return {}
        
    token = get_token()
    if not token:
        return {}
        
    headers = {
        "Authorization": f"Bearer {token}",
        "X-DIGIKEY-Client-Id": CLIENT_ID,
        "X-DIGIKEY-Locale-Site": "US",
        "X-DIGIKEY-Locale-Language": "en",
        "X-DIGIKEY-Locale-Currency": "USD",
        "Content-Type": "application/json",
        "Accept": "application/json"
    }
    
    # Using Keyword Search endpoint
    url = "https://api.digikey.com/products/v4/search/keyword"
    payload = {
        "keywords": part_number,
        "recordCount": 1
    }
    
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            products = data.get("ExactMatches", [])
            if not products:
                products = data.get("Products", [])
                
            if products:
                prod = products[0]
                desc_obj = prod.get("Description", {})
                desc = desc_obj.get("DetailedDescription") or desc_obj.get("ProductDescription") or ""
                mfr = prod.get("Manufacturer", {}).get("Name") or ""
                return {"description": desc, "manufacturer": mfr}
        else:
            # print(f"DigiKey API returned {resp.status_code}: {resp.text}")
            pass
    except Exception as e:
        print(f"Error calling DigiKey API: {e}")
        
    return {}
