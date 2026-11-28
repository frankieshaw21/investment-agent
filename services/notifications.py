"""Notification transport shared by news and risk services."""
import os
import requests

def _send_notification(title, content):
    """统一推送：走 Bark（iOS），未配置或失败时打印到控制台。"""
    bark_url = os.getenv("BARK_URL")
    if bark_url:
        try:
            # 用 POST 表单提交，避免长文本/换行撑爆 URL
            with requests.Session() as s:
                s.trust_env = False
                s.post(
                    bark_url.rstrip("/"),
                    data={
                        "title": title,
                        "body": content,
                        "group": "DataBoard",
                        "icon": "https://img.icons8.com/color/96/combo-chart.png",
                    },
                    timeout=10,
                )
            return True
        except Exception:
            pass

    # 未配置 Bark 或推送失败：打印到控制台
    print(f"\n[通知] {title}: {content}\n")
    return False


