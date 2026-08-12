import requests

agency_name = "經濟部水利署水利規劃分署"
print(f"正在向 API 查詢「{agency_name}」的資料...\n")

api_url = "https://pcc-api.openfun.app/api/getinfo" 
params = {"agency": agency_name}

try:
    response = requests.get(api_url, params=params)
    response.raise_for_status()
    data = response.json()
    
    print("=== 🕵️‍♂️ 深度健檢結果 ===")
    
    if isinstance(data, dict):
        print("API 回傳的是一個字典 (Dictionary)！\n")
        print("👇 它的第一層標籤 (Keys) 叫做：")
        print(list(data.keys()))
        print("\n👇 完整的原始資料長相如下：")
        print(data)
    else:
        print(f"API 回傳的類型是：{type(data)}")
        print(data)

except Exception as e:
    print(f"❌ 發生錯誤: {e}")