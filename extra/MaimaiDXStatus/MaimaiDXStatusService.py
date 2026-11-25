"""舞萌 DX 服务状态监控.

从 https://mai.chongxi.us/api/bot 拉取六个探针服务（NET / 会员 / 标题 / 公众号(NET) /
公众号(二维码) / 计费）的当前状态与延迟，保留最近 100 次采样，渲染总览图和单服务延迟统计图。
"""

import datetime
import io
import threading
from collections import deque
from typing import NotRequired, Optional, TypedDict

import matplotlib.ticker
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import PIL.Image
import PIL.ImageDraw
import requests

from abstract.bases import PIL_FONT
from abstract.bases.importer import local_time


class MaimaiDXNodeStatusData(TypedDict):
    """services[] 中的单个探针服务."""

    key: str
    name: str
    state: str
    state_text: str
    latency: Optional[int]  # ms
    duration_text: str


class MaimaiDXLatencyData(TypedDict):
    """接口中的整体延迟概况, 目前仅用于类型描述."""

    current_ms: int
    load_text: str
    volatility_text: str


class MaimaiDXReportsData(TypedDict):
    """最近 1 小时的用户上报统计."""

    anomaly_count: int
    normal_count: int


class MaimaiDXStatusServiceData(TypedDict):
    """GET https://mai.chongxi.us/api/bot 的响应."""

    version: str
    timestamp: str  # iso format
    status: str
    status_text: str
    incident_level: str
    verdict: str
    verdict_text: str
    services: list[MaimaiDXNodeStatusData]
    summary: str
    latency: NotRequired[MaimaiDXLatencyData]
    reports: NotRequired[MaimaiDXReportsData]
    broadcast: NotRequired[Optional[dict[str, str]]]
    url: NotRequired[str]


# 服务状态 -> 色块颜色, 键的顺序即图例顺序
STATE_COLORS: dict[str, tuple[int, int, int]] = {
    'ok': (92, 221, 139),  # 绿色
    'recovering': (23, 162, 184),  # 青色
    'degraded': (255, 193, 7),  # 黄色
    'down': (220, 53, 69),  # 红色
    'maintenance': (13, 110, 253),  # 蓝色
    'nodata': (128, 128, 128),  # 灰色
}

# 服务状态 -> 状态文案
STATE_TEXTS: dict[str, str] = {
    'ok': '正常',
    'recovering': '性能恢复',
    'degraded': '性能下降',
    'down': '宕机',
    'maintenance': '维护中',
    'nodata': '无数据',
}

# 服务状态 -> 白底阅读用的深色文字, 夜间使用 STATE_COLORS 的亮色
STATE_TEXT_COLORS: dict[str, tuple[int, int, int]] = {
    'ok': (34, 139, 87),  # 深绿色
    'recovering': (14, 116, 144),  # 深青色
    'degraded': (184, 134, 11),  # 暗黄色
    'down': (200, 35, 51),  # 深红色
    'maintenance': (13, 90, 200),  # 深蓝色
    'nodata': (110, 110, 110),  # 深灰色
}

# 总判定 -> 服务状态
VERDICT_TO_STATE: dict[str, str] = {
    'normal': 'ok',
    'recovering': 'recovering',
    'degraded': 'degraded',
    'outage': 'down',
    'maintenance': 'maintenance',
    'nodata': 'nodata',
}


def _palette(night: bool) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """返回 (背景色, 文字色, 次要文字色)."""
    if night:
        return (0, 0, 0), (255, 255, 255), (170, 170, 170)  # 黑色, 白色, 浅灰色
    return (255, 255, 255), (0, 0, 0), (110, 110, 110)  # 白色, 黑色, 深灰色


def _state_text_color(state: str, night: bool) -> tuple[int, int, int]:
    """状态文字颜色: 白底用深色, 黑底用亮色."""
    if state in STATE_TEXT_COLORS:
        return STATE_COLORS[state] if night else STATE_TEXT_COLORS[state]
    return (255, 255, 255) if night else (0, 0, 0)


def _verdict_text_color(verdict: str, night: bool) -> tuple[int, int, int]:
    """总判定文字颜色, 未识别的判定沿用正文颜色."""
    state = VERDICT_TO_STATE.get(verdict)
    return _state_text_color(state, night) if state else _state_text_color('', night)


def _text_width(draw: PIL.ImageDraw.ImageDraw, text: str, font) -> int:
    """返回文本渲染后的宽度(像素), 四舍五入到整数."""
    bbox = draw.textbbox((0, 0), text, font=font)
    return round(bbox[2] - bbox[0])


def _clip(text: str, limit: int) -> str:
    """超长文本截断并追加省略号."""
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _time_ago(now: datetime.datetime, time: datetime.datetime) -> str:
    """把时间差格式化为「N分钟前」, 不足一分钟为「刚刚」."""
    minutes = max(0, int((now - time).total_seconds() / 60))
    return '刚刚' if minutes == 0 else f'{minutes}分钟前'


def _draw_legend(
        draw: PIL.ImageDraw.ImageDraw, items: list[tuple[tuple[int, int, int], str]], font,
        text_color: tuple[int, int, int], *,
        right: float, top: float, bottom: float,
        box_size: int = 36, margin: int = 30, columns: int = 3
):
    """在 [top, bottom] 区域内靠右绘制图例, 超过 columns 列自动换行."""
    rows = [items[i:i + columns] for i in range(0, len(items), columns)]
    row_height = box_size + 24
    y = top + max(0, (bottom - top - len(rows) * row_height) / 2)
    for row in rows:
        widths = [_text_width(draw, label, font) + box_size + 15 for _, label in row]
        x = right - (sum(widths) + margin * (len(row) - 1))
        for (color, label), item_width in zip(row, widths):
            bbox = draw.textbbox((0, 0), label, font=font)
            text_y = y + (box_size - (bbox[3] - bbox[1])) / 2 - bbox[1]
            draw.rectangle([(x, y), (x + box_size, y + box_size)], fill=color)
            draw.text((x + box_size + 15, text_y), label, font=font, fill=text_color)
            x += item_width + margin
        y += row_height


class MaimaiDXNodeStatus:
    """一次采样中某个服务的状态."""

    def __init__(self, data: MaimaiDXNodeStatusData, time: datetime.datetime):
        self.KEY: str = data['key']
        self.NAME: str = data['name']
        self.STATE: str = data['state']
        self.STATE_TEXT: str = data['state_text']
        self.LATENCY: Optional[int] = data['latency']
        self.DURATION_TEXT: str = data['duration_text']
        self.TIME = time


class MaimaiDXNode:
    """单个探针服务, 保存最近 100 次采样的状态历史（``STATUSES[0]`` 为最新）."""

    def __init__(self, key: str, name: str):
        self.KEY: str = key
        self.NAME: str = name
        self.STATUSES: deque[MaimaiDXNodeStatus] = deque(maxlen=100)  # appendleft, [0] 最新

    def update(self, data: MaimaiDXNodeStatusData, time: datetime.datetime) -> MaimaiDXNodeStatus:
        """追加一次采样, 返回新的状态对象."""
        self.NAME = data['name']
        status = MaimaiDXNodeStatus(data, time)
        self.STATUSES.appendleft(status)
        return status

    def render(self, night: bool = False) -> bytes:
        """
        渲染单个服务的状态行.

        包含服务名称/标识、当前状态、延迟、最近 100 次采样的状态条（按记录数铺满整行），
        以及状态条两端的时间和 ``duration_text``。

        :param night: 是否使用黑底白字
        :type night: bool
        :return: 图像字节数据
        :rtype: bytes
        """
        width, height = 2400, 400
        padding = width * 0.02  # 内边距
        bar_height = height * 0.2  # 状态栏高度
        bar_width = width - 2 * padding
        status_bar_y = height * 0.35  # 状态栏 Y 坐标
        font = PIL_FONT.font_variant(size=int(width * 0.0267))
        small_font = PIL_FONT.font_variant(size=36)
        info_font = PIL_FONT.font_variant(size=36)

        bg_color, text_color, muted_color = _palette(night)
        image = PIL.Image.new('RGB', (width, height), bg_color)
        draw = PIL.ImageDraw.Draw(image)

        latest = self.STATUSES[0] if self.STATUSES else None

        # 服务名称 + 服务标识
        draw.text((padding, 28), self.NAME, font=font, fill=text_color)
        key_x = padding + _text_width(draw, self.NAME, font) + 24
        draw.text((key_x, 44), f'({self.KEY})', font=small_font, fill=muted_color)

        # 当前状态 + 延迟
        if latest is None:
            draw.text((key_x + _text_width(draw, f'({self.KEY})', small_font) + 40, 28),
                      '暂无数据', font=font, fill=muted_color)
        else:
            state_text = latest.STATE_TEXT or STATE_TEXTS.get(latest.STATE, latest.STATE)
            state_x = key_x + _text_width(draw, f'({self.KEY})', small_font) + 40
            draw.text((state_x, 28), state_text, font=font,
                      fill=_state_text_color(latest.STATE, night))

            latency_text = f'延迟 {latest.LATENCY} ms' if latest.LATENCY else '延迟 -'
            draw.text((width - padding - _text_width(draw, latency_text, small_font) - 10, 44),
                      latency_text, font=small_font, fill=muted_color)

        # 状态历史条, 从左到右由旧到新
        statuses = list(self.STATUSES)[::-1]
        bar_end = padding
        if statuses:
            # 色块按当前记录数铺满整条状态栏
            block_width = bar_width / (len(statuses) + 0.3 * (len(statuses) - 1))
            gap = block_width * 0.3
            for i, status in enumerate(statuses):
                block_color = STATE_COLORS.get(status.STATE, STATE_COLORS['nodata'])
                block_x = padding + i * (block_width + gap)
                draw.rounded_rectangle(
                    [(block_x, status_bar_y), (block_x + block_width, status_bar_y + bar_height)],
                    radius=block_width / 2, fill=block_color
                )
            bar_end = padding + len(statuses) * block_width + (len(statuses) - 1) * gap
        else:
            draw.rounded_rectangle(
                [(padding, status_bar_y), (padding + bar_width, status_bar_y + bar_height)],
                radius=bar_height / 2,
                fill=(229, 229, 229) if not night else (40, 40, 40)  # 浅灰色 / 深灰色
            )
            empty_text = '暂无数据'
            draw.text((width / 2 - _text_width(draw, empty_text, info_font) / 2, status_bar_y + bar_height / 2 - 20),
                      empty_text, font=info_font, fill=muted_color)

        # 时间信息
        info_y = status_bar_y + bar_height + height * 0.05
        if statuses:
            now = local_time()
            earliest_text = _time_ago(now, statuses[0].TIME)
            draw.text((padding, info_y), earliest_text, font=info_font, fill=muted_color)
            if (now - statuses[-1].TIME).total_seconds() < 60:
                latest_text = '现在'
            else:
                latest_text = _time_ago(now, statuses[-1].TIME)
            latest_x = max(bar_end - _text_width(draw, latest_text, info_font),
                           padding + _text_width(draw, earliest_text, info_font) + 24)
            latest_x = min(latest_x, width - padding - _text_width(draw, latest_text, info_font))
            draw.text((latest_x, info_y), latest_text, font=info_font, fill=muted_color)

            # 持续/恢复时间描述
            if latest is not None and latest.DURATION_TEXT:
                draw.text((width / 2 - _text_width(draw, latest.DURATION_TEXT, info_font) / 2, info_y),
                          latest.DURATION_TEXT, font=info_font, fill=text_color)

        byte_arr = io.BytesIO()
        image.save(byte_arr, format='PNG')
        return byte_arr.getvalue()

    def stat_render(self) -> bytes:
        """
        渲染单个服务的延迟统计图.

        - 散点: 每次采样的 ``latency``;
        - 蓝色折线: 5 点移动平均, 以当前点为中心取前后各两点, 段首尾不足 5 点时
          按实际存在的 4/3 点取平均; 访问失败（``latency`` 为空）处断开, 少于 3 个点的段不画线;
        - 绿色虚线: 全部有效采样的平均值;
        - 红色竖线: 延迟缺失（访问失败/无数据）的采样时刻, 维护中不画;
        - 横轴: 距现在多少分钟, 0 在右侧.

        :return: 图像字节数据
        :rtype: bytes
        """
        width, height = 1200, 700
        statuses = list(self.STATUSES)[::-1]  # 从左到右由旧到新

        # 直接使用 Figure/FigureCanvasAgg, 不碰 pyplot 的全局当前图表, 避免并发渲染互相干扰
        fig = Figure(figsize=(width / 100, height / 100), dpi=100)
        FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        try:
            if not statuses:
                ax.text(0.5, 0.5, '暂无延迟数据', ha='center', va='center', fontsize=36)
                ax.set_axis_off()
                byte_arr = io.BytesIO()
                fig.savefig(byte_arr, format='PNG')
                return byte_arr.getvalue()

            now = local_time()
            # 横轴为「距现在多少分钟」, 数值越大越早, 0 在右侧
            points = [max(0.0, (now - status.TIME).total_seconds() / 60) for status in statuses]
            duration = max(points)

            valid = [(x, status.LATENCY) for x, status in zip(points, statuses) if status.LATENCY]
            # 延迟缺失的采样点: 维护中是预期内的, 不画红线; 其余按访问失败标记
            failures = [x for x, status in zip(points, statuses)
                        if not status.LATENCY and status.STATE != 'maintenance']

            # 按连续的有效采样分段, 访问失败处断开
            runs: list[list[tuple[float, int]]] = []
            last_index = None
            for i, status in enumerate(statuses):
                if not status.LATENCY:
                    last_index = None
                    continue
                if last_index == i - 1:
                    runs[-1].append((points[i], status.LATENCY))
                else:
                    runs.append([(points[i], status.LATENCY)])
                last_index = i

            # 每段独立做 5 点移动平均: 边界不足 5 点时按实际存在的 4/3 点取平均
            line_labeled = False
            for run in runs:
                if len(run) < 3:  # 少于 3 个点的平均没有意义
                    continue
                xs = [x for x, _ in run]
                ys = []
                for i in range(len(run)):
                    window = run[max(0, i - 2):i + 3]
                    ys.append(sum(value for _, value in window) / len(window))
                ax.plot(xs, ys, color='blue', linewidth=2,
                        label=None if line_labeled else '5点平均值')
                line_labeled = True

            if valid:
                ax.scatter([x for x, _ in valid], [value for _, value in valid], s=50, alpha=0.7, label='延迟')
                average = sum(value for _, value in valid) / len(valid)
                ax.axhline(y=average, color='green', linestyle='--', linewidth=2,
                           label=f'总平均值 {average:.0f} ms')

            # 延迟缺失的采样点（访问失败/无数据）统一用红色竖线标记
            if failures:
                ax.axvline(x=failures[0], color='red', linestyle='--', alpha=0.5, label='访问失败')
                for x in failures[1:]:
                    ax.axvline(x=x, color='red', linestyle='--', alpha=0.5)

            ax.grid(True, linestyle='--', alpha=0.7)
            margin = max(duration * 0.03, 0.5)
            ax.set_xlim(duration + margin, -margin)  # 左侧为较早时间, 右侧为现在
            # 去掉右侧留白产生的负数刻度; 设刻度可能扩展坐标范围, 再固定一次
            ax.set_xticks([tick for tick in ax.get_xticks() if tick >= 0])
            ax.set_xlim(duration + margin, -margin)

            if valid:
                ax.set_yscale('log')
                ax.yaxis.set_major_formatter(matplotlib.ticker.ScalarFormatter())
                ax.yaxis.set_minor_formatter(matplotlib.ticker.ScalarFormatter())

            if valid or failures:
                # 图例放在坐标区上方, 避免遮住右上角的延迟数据点
                ax.legend(loc='lower center', bbox_to_anchor=(0.5, 1.0), ncol=4,
                          frameon=False, fontsize=12, handlelength=1.6, columnspacing=1.8)

            if not valid:
                ax.set_yticks([])
                if failures:
                    empty_text = '全部采样访问失败, 暂无延迟数据'
                elif any(status.STATE == 'maintenance' for status in statuses):
                    empty_text = '采样期间服务维护中, 暂无延迟数据'
                else:
                    empty_text = '暂无延迟数据'
                ax.text(0.5, 0.9, empty_text, transform=ax.transAxes,
                        ha='center', va='center', fontsize=16, color='red')

            ax.set_title(f'{self.NAME} ({self.KEY}) 延迟统计', fontsize=24, pad=34)
            ax.set_xlabel('距现在（分钟）', fontsize=18)
            ax.set_ylabel('延迟（毫秒，对数刻度）' if valid else '延迟（毫秒）', fontsize=18)
            ax.tick_params(axis='both', labelsize=14)
            fig.subplots_adjust(left=0.1, top=0.86, bottom=0.15)
            fig.text(0.05, 0.05, '数据来源于 isMaiDown by Chongxi', fontsize=14)

            byte_arr = io.BytesIO()
            fig.savefig(byte_arr, format='PNG')
            return byte_arr.getvalue()
        finally:
            fig.clear()


class MaimaiDXStatusService:
    """拉取并渲染舞萌 DX 服务状态, 单例见 ``MAIMAIDX_STATUS_SERVICE``."""

    # 首次拉取成功前 result 最多等待的秒数
    READY_TIMEOUT = 5
    # 新状态持续超过这么久才播报, 避免服务抖动刷屏
    DEBOUNCE_SECONDS = 3 * 60
    # 只有涉及这些状态的切换才播报(恢复时也播)
    ABNORMAL_STATES = frozenset({'down', 'degraded'})

    def __init__(self):
        self._update_time: datetime.datetime
        self._nodes: dict[str, MaimaiDXNode] = {}
        self._meta: Optional[MaimaiDXStatusServiceData] = None
        self._got_data = threading.Event()
        self._settled_states: dict[str, str] = {}
        self.ready = False

    @property
    def result(self) -> tuple[datetime.datetime, dict[str, MaimaiDXNode]]:
        """至多等待 READY_TIMEOUT 秒的首次拉取, 超时抛 TimeoutError 交给调用方处理."""
        if not self._got_data.wait(self.READY_TIMEOUT):
            raise TimeoutError('舞萌 DX 状态数据尚未就绪.')
        return self._update_time, self._nodes

    def _state_duration(self, node: MaimaiDXNode) -> float:
        """当前状态已持续的秒数(按接口时间戳, 采样越密越精确)."""
        latest = node.STATUSES[0]
        first = latest
        for status in node.STATUSES:
            if status.STATE != latest.STATE:
                break
            first = status
        return (latest.TIME - first.TIME).total_seconds()

    def update_status(self) -> dict[str, MaimaiDXNodeStatusData]:
        """
        拉取一次接口数据, 追加到各服务的历史中.

        首次出现的服务会新建节点; 新状态持续超过 DEBOUNCE_SECONDS 且涉及异常状态时,
        该服务才会出现在返回值里(恢复正常也会播报).
        请求或响应解析失败时将 ``ready`` 置为 False 并抛出原异常.

        :return: 需要播报状态变化的服务, 键为服务标识（``key``）
        :rtype: dict[str, MaimaiDXNodeStatusData]
        """
        output: dict[str, MaimaiDXNodeStatusData] = {}
        try:
            response = requests.get(
                url='https://mai.chongxi.us/api/bot',
                timeout=60
            )
            response.raise_for_status()
            data: MaimaiDXStatusServiceData = response.json()
            time = datetime.datetime.fromisoformat(data['timestamp'])
            if time.tzinfo is None:
                time = time.astimezone()

            for node_data in data['services']:
                key = node_data['key']
                node = self._nodes.get(key)
                if node is None:
                    node = self._nodes[key] = MaimaiDXNode(key, node_data['name'])
                node.update(node_data, time)

                settled_state = self._settled_states.get(key)
                current_state = node_data['state']
                if settled_state is None:  # 该服务第一次出现, 先记录不作播报
                    self._settled_states[key] = current_state
                    continue
                if current_state == settled_state:
                    continue
                if self._state_duration(node) <= self.DEBOUNCE_SECONDS:
                    continue  # 新状态还没稳定, 继续等

                self._settled_states[key] = current_state
                if current_state in self.ABNORMAL_STATES or settled_state in self.ABNORMAL_STATES:
                    output[key] = node_data
        except Exception:
            self.ready = False
            raise

        self._meta = data
        self._update_time = local_time()
        self.ready = True
        self._got_data.set()
        return output

    def render(self, night: bool = False) -> bytes:
        """
        渲染所有服务状态为一张长图.

        从上到下依次是: 缓存数据警告（可选）、公告（可选）、更新时间 / 总判定 / 服务端版本 /
        状态图例、六个服务的状态行、数据来源 / 上报统计 / 摘要.

        :param night: 是否使用黑底白字
        :type night: bool
        :return: 图像字节数据
        :rtype: bytes
        """
        update_time, all_nodes = self.result
        # result 只在 _meta 写入后才会返回, 这里收窄一次, 省掉构造空 TypedDict 的假数据
        assert self._meta is not None, 'result 已就绪时 _meta 必定存在.'
        meta = self._meta

        width = 2400
        header_height = 180
        warning_height = 100 if not self.ready else 0
        broadcast = ' '.join(((meta.get('broadcast') or {}).get('msg') or '').split())
        broadcast_height = 100 if broadcast else 0
        footer_height = 180

        bg_color, text_color, muted_color = _palette(night)

        # 警告条: API 不可用, 展示的是缓存数据
        warning_image = None
        if not self.ready:
            warning_image = PIL.Image.new('RGB', (width, warning_height), bg_color)
            warning_draw = PIL.ImageDraw.Draw(warning_image)
            warning_draw.text((50, 25), 'API 暂时不可用, 使用缓存数据, 注意数据时间',
                              font=PIL_FONT.font_variant(size=48), fill=(255, 0, 0))  # 红色

        # 公告条
        broadcast_image = None
        if broadcast:
            broadcast_image = PIL.Image.new('RGB', (width, broadcast_height), bg_color)
            broadcast_draw = PIL.ImageDraw.Draw(broadcast_image)
            broadcast_draw.text((50, 30), f'公告: {_clip(broadcast, 46)}',
                                font=PIL_FONT.font_variant(size=40), fill=(255, 165, 0))  # 橙色

        # 顶部: 更新时间 + 总判定 + 图例
        header_image = PIL.Image.new('RGB', (width, header_height), bg_color)
        draw = PIL.ImageDraw.Draw(header_image)
        font = PIL_FONT.font_variant(size=48)
        small_font = PIL_FONT.font_variant(size=36)

        draw.text((50, 20), f"更新时间: {update_time.strftime('%Y-%m-%d %H:%M:%S')}",
                  font=font, fill=text_color)

        verdict_text = meta.get('verdict_text') or meta.get('status_text') or ''
        if verdict_text:
            label = '总判定: '
            draw.text((50, 95), label, font=font, fill=text_color)
            x = 50 + _text_width(draw, label, font)
            draw.text((x, 95), verdict_text, font=font,
                      fill=_verdict_text_color(meta.get('verdict') or '', night))
            version = meta.get('version') or ''
            if version:
                draw.text((x + _text_width(draw, verdict_text, font) + 40, 108),
                          f'服务端版本: {version}', font=small_font, fill=muted_color)

        _draw_legend(
            draw,
            [(STATE_COLORS[state], STATE_TEXTS[state]) for state in STATE_COLORS],
            PIL_FONT.font_variant(size=40), text_color,
            right=width - 50, top=15, bottom=header_height - 15
        )

        # 底部: 数据来源 + 上报统计 + 摘要
        footer_image = PIL.Image.new('RGB', (width, footer_height), bg_color)
        footer_draw = PIL.ImageDraw.Draw(footer_image)
        footer_font = PIL_FONT.font_variant(size=44)
        footer_draw.text((50, 20), '数据来源于 isMaiDown by Chongxi', font=footer_font, fill=text_color)

        reports = meta.get('reports')
        if reports:
            reports_text = f"近1小时上报: 异常 {reports['anomaly_count']} / 正常 {reports['normal_count']}"
            footer_draw.text(
                (width - 50 - _text_width(footer_draw, reports_text, footer_font), 20),
                reports_text, font=footer_font, fill=text_color
            )

        summary = ' '.join((meta.get('summary') or '').split())
        if summary:
            footer_draw.text((50, 105), _clip(summary, 60),
                             font=PIL_FONT.font_variant(size=36), fill=muted_color)

        # 获取每个节点的渲染结果
        node_images = []
        for node in all_nodes.values():
            node_bytes = node.render(night)
            node_images.append(PIL.Image.open(io.BytesIO(node_bytes)))

        # 计算总高度
        total_height = (warning_height + broadcast_height + header_height
                        + sum(img.height for img in node_images) + footer_height)
        result_image = PIL.Image.new('RGB', (width, total_height), bg_color)

        # 拼接图像
        current_y = 0
        if warning_image is not None:
            result_image.paste(warning_image, (0, current_y))
            current_y += warning_height
        if broadcast_image is not None:
            result_image.paste(broadcast_image, (0, current_y))
            current_y += broadcast_height
        result_image.paste(header_image, (0, current_y))
        current_y += header_height
        for img in node_images:
            result_image.paste(img, (0, current_y))
            current_y += img.height
        result_image.paste(footer_image, (0, current_y))

        byte_arr = io.BytesIO()
        result_image.save(byte_arr, format='PNG')
        return byte_arr.getvalue()


MAIMAIDX_STATUS_SERVICE = MaimaiDXStatusService()
