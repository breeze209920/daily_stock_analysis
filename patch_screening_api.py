import os

file_path = "api/v1/endpoints/screening.py"
with open(file_path, "r") as f:
    content = f.read()

new_endpoint = """
@router.get("/custom_screen")
async def get_custom_screen():
    import json
    import os
    file_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__)))), 'data', 'custom_screen.json')
    if os.path.exists(file_path):
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return {"stocks": []}
    return {"stocks": []}
"""

if "@router.get(\"/custom_screen\")" not in content:
    content += new_endpoint
    with open(file_path, "w") as f:
        f.write(content)
    print("API endpoint /custom_screen added.")
else:
    print("Endpoint already exists.")
