"""
辅助脚本：从业务层 API 自动生成 paper_map.json

用法：
    python gen_paper_map.py --username admin --password 123456
    python gen_paper_map.py --username admin --password 123456 --output paper_map.json
"""

import argparse
import json
import requests

BACKEND_URL = "http://localhost:8000"


def main():
    parser = argparse.ArgumentParser(description="生成 paper_map.json")
    parser.add_argument("--username", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--output", default="paper_map.json")
    args = parser.parse_args()

    # 登录
    resp = requests.post(
        f"{BACKEND_URL}/token",
        data={"username": args.username, "password": args.password},
    )
    resp.raise_for_status()
    token = resp.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 获取论文列表
    resp = requests.get(f"{BACKEND_URL}/papers/", headers=headers)
    resp.raise_for_status()
    papers = resp.json().get("papers", resp.json())

    paper_map = {}
    for p in papers:
        filename = p["filename"]
        doc_id   = p["id"]
        paper_map[filename] = doc_id
        print(f"  {filename} → doc_id={doc_id}  (状态: {p.get('status', '?')})")

    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(paper_map, f, ensure_ascii=False, indent=2)

    print(f"\npaper_map.json 已保存至 {args.output}（共 {len(paper_map)} 篇）")


if __name__ == "__main__":
    main()
