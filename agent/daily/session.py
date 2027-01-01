"""Shared, side-effect-free login and transport checks for all clients."""
from __future__ import annotations

from dataclasses import dataclass
from math import dist
import re

from daily.screen import DIALOG_DANGER, Point, Word
from routine import Platform


@dataclass(frozen=True)
class Scene:
    name: str
    button: Point | None = None
    page: str = ""

    def matches(self, other: Scene | None) -> bool:
        return bool(other and self.name == other.name and self.page == other.page
                    and (self.button == other.button
                         or self.button and other.button and dist(self.button, other.button) <= 6))


TITLE = "标题页"
ACCOUNT_LINK = "账号关联提示"
DOWNLOAD = "资源下载"
OPTIMIZE = "资源优化"
RESTART = "更新后需重启"
LOGIN = "需手动登录或验证"
BLOCKED = "需人工处理"
READY = "已识别日常页面"
RECONNECT = "网络连接中断"
UNKNOWN = "尚未识别页面"


def boot_scene(words: list[Word], *, platform: Platform = Platform.ANDROID) -> Scene | None:
    def unique(text: str, x1: int, y1: int, x2: int, y2: int) -> Point | None:
        matches = [w for w in words if w.text == text and w.score >= 0.65]
        if len(matches) != 1 or matches[0].score < 0.90:
            return None
        x, y = matches[0].center
        return (x, y) if x1 <= x <= x2 and y1 <= y <= y2 else None

    labels = [w.text for w in words if w.score >= 0.60]
    if any(re.search(r"账号登录|手机登录|验证码|扫码登录|重新登录|登录失效|实名认证|账号验证|安全验证|密码登录|其他设备登录|账号切换|退出账号|用户协议|隐私政策", s)
           or s in {"登录", "切换账号"} for s in labels):
        return Scene(LOGIN)
    if platform.international and any(re.search("账号关联|关联账号|数据继承|稍后设置", s) for s in labels):
        # Only the observed Steam prompt may be postponed. The title page can
        # remain visible behind it, but extra modal text or controls are unsafe.
        prompt = "".join(w.text for w in words if w.score >= .5)
        if (platform != Platform.STEAM or DIALOG_DANGER.search(prompt)
                or re.search("数据继承|充值|兑换|同意|确认|取消|切换|退出|维护|重试|重连", prompt)):
            return Scene(LOGIN)
        heading = unique("推荐进行账号关联", 500, 110, 780, 180)
        defer = unique("稍后设置", 420, 510, 580, 585)
        link = unique("进行账号关联", 660, 510, 880, 585)
        # The title logo shows through the translucent sides of the Steam
        # prompt. Ignore only its known fragments at their original positions.
        logo = {"SHAD": (456, 306), "ERSE": (858, 305), "WOR": (347, 380), "OND": (928, 380)}
        body = [w for w in words if w.score >= .5 and 270 <= w.center[0] <= 1010 and 100 <= w.center[1] <= 600
                and not (w.text in logo and dist(w.center, logo[w.text]) <= 20)
                and w.text not in {"推荐进行账号关联", "稍后设置", "进行账号关联"}]
        text = "".join(w.text for w in sorted(body, key=lambda w: (w.center[1], w.center[0])))
        if (heading and defer and link and all(w.score >= .60 for w in body)
                and re.fullmatch(r"关联账号后[，,]?可以通过登录已关联的账号恢复《?影之诗[：:]?超凡世界》?的游戏数据[，,]?以继续游戏[。.]?", text)):
            return Scene(ACCOUNT_LINK, defer, page="稍后设置")
        return Scene(LOGIN)
    if any(re.search(r"网络异常|连接失败|连接中断|网络错误|网络连接已断开|重新连接|断线重连", s) for s in labels):
        # Require a complete modal. A lone 'retry' might submit a purchase or
        # enter another match. Never infer consent from a generic OK button.
        controls = [w for w in words if 320 <= w.center[0] <= 960 and 450 <= w.center[1] <= 610]
        body = [w for w in words if 270 <= w.center[0] <= 1010 and 220 <= w.center[1] < 450]
        if (len(controls) == len(body) == 1 and body[0].score >= 0.95
                and re.fullmatch(r"(?:网络(?:连接)?(?:异常|失败|中断|已断开|错误)|与服务器的连接中断|连接失败)"
                                 r"[，,。！!]?请?(?:检查网络后)?(?:重新连接|重试)?[。！!]?", body[0].text)
                and any(unique(s, 470, 80, 810, 215) for s in ("提示", "网络异常", "网络错误", "连接失败", "错误"))
                and not any(re.search("购买|充值|支付|消费|消耗|取消|同意|匹配|对战(?!通行证)|领取|维护|退出|切换", s)
                            for s in labels)
                and controls[0].text in {"重试", "重新连接", "重新连接服务器"}
                and controls[0].score >= 0.95
                and unique(controls[0].text, 510, 460, 770, 590)):
            return Scene(RECONNECT, controls[0].center, page=controls[0].text)
        return Scene(BLOCKED)
    if any(re.search("游戏有更新.*重启", s) for s in labels):
        button = unique("好的", 530, 486, 750, 580)
        if (button and unique("确认", 520, 125, 760, 215)
                and unique("游戏有更新请重启", 460, 292, 820, 400)
                and not any(re.search("购买|支付|消费|取消|充值|花费|同意|退出账号", s) for s in labels)):
            return Scene(RESTART, button)
        return Scene(BLOCKED)
    if any("正在根据您的设备优化游戏" in s for s in labels):
        return Scene(OPTIMIZE)
    if any("正在下载运行游戏所需的数据" in s or "下载速度" in s for s in labels):
        return Scene(DOWNLOAD)
    button = unique("点击开始游戏", 460, 595, 820, 690)
    if not button:
        return None
    if platform.international:
        # The international title page has data linking beside Menu. Never touch either button.
        menu = unique("菜单", 90, 20, 130, 54)
        # Seasonal artwork can wash out individual characters in the small ID label.
        if not (unique("关联数据", 260, 20, 315, 54)
                and (unique("点击显示ID", 1150, 630, 1255, 680) or unique("CRIWARE", 30, 630, 80, 680))):
            return None
        if any(re.search("用户中心|平台选择|扫一扫", s) for s in labels):
            return Scene(BLOCKED)
    elif "扫一扫" in labels:
        # Android inserts a row below the menu. Require all four aligned labels.
        menu = unique("菜单", 96, 26, 122, 50)
        if not menu:
            return Scene(BLOCKED)
        x, y = menu
        rows = (("扫一扫", 60), ("用户中心", 120), ("平台选择", 180))
        if not all(unique(label, x - 12, y + dy - 10, x + 12, y + dy + 10) for label, dy in rows):
            return None
    elif unique("用户中心", 15, 70, 230, 128) and unique("平台选择", 15, 130, 230, 190):
        menu = unique("菜单", 15, 5, 230, 68)
    else:
        return None
    if not menu or any(re.search("取消|确定|同意|确认|维护|网络异常|连接失败|关闭|下载|公告|购买|支付|好的|消费|充值|领取|教程", s)
                       for s in labels):
        return Scene(BLOCKED)
    # The start prompt remains visible behind the loading overlay.
    if any("正在加载" in s for s in labels):
        return None
    return Scene(TITLE, button)
