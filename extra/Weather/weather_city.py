import time, itertools, pandas, datetime, io
from typing import Callable, Optional, TypedDict

from abstract.bases.importer import matplotlib, PIL, SENTINEL

from abstract.bases.log import LOG
from abstract.apis.table import GROUP_OPTION_TABLE
from abstract.message import GroupMessage
from abstract.target import Group

from .weather import WEATHER_API, WeatherAPI
from .exceptions import CityNotFound


class _Predict(TypedDict):
    fxTime: datetime.datetime
    status: Optional[str]


class WeatherCity:
    """
    A class to fetch and manage weather information for a specified city.

    The new v1 weather endpoints only accept coordinates, so a city is identified by
    the latitude/longitude returned from the geo lookup.

    Attributes:
        api (WeatherAPI): An instance of the WeatherAPI to interact with the weather service.
        city_name (str): The display name of the specified city.
        lat (float): The latitude of the city, used by every v1 weather endpoint.
        lon (float): The longitude of the city.
    Methods:
        get_weather_now() -> dict: Fetches current weather (temperature, humidity, condition, rain flag).
        get_weather_now_text() -> str: Formats the current weather as a message.
        get_weather_day(delay=0) -> dict: Fetches the daily forecast (0 = today, 1 = tomorrow, ...).
        get_weather_day_text(delay=0) -> str: Formats a daily forecast as a message.
        get_weather_hourly() -> bytes: Renders the 24-hour forecast chart.
        get_weather_daily() -> bytes: Renders the 7-day forecast chart.
        get_minutely_rain_change() -> Optional[str]: Detects a precipitation change within 30 minutes.
    """
    def __init__(self, city: str, api: WeatherAPI = WEATHER_API):
        self.api = api
        search_result = api.search_city(city)
        self.city_name = search_result['location'][0]['name']
        # 新版 v1 接口只认经纬度, 城市 ID 不再参与天气查询
        self.lat = float(search_result['location'][0]['lat'])
        self.lon = float(search_result['location'][0]['lon'])
        # 上次通报的降水变化 (目标状态, 预报时间), SENTINEL 表示尚未通报过
        self.predicted = SENTINEL
        self.cache = {}

    def flush_cache(self, function: Optional[Callable] = None):
        if function is None:
            self.cache = {}
            return self
        
        # 获取方法名称，处理绑定方法
        method_name = function.__name__
        if method_name in self.cache:
            del self.cache[method_name]
        
        # 返回原函数，因为它已经是绑定方法，会自动传入 self
        return function

    def get_weather_day(self, delay = 0) -> dict[str, tuple[int, int] | tuple[str, str, bool] | tuple[int, str, bool]]:
        """
        Fetches the daily forecast for the given delay.
        {
        temp: (tuple): Minimum and maximum temperatures.
        weather: (tuple): Day and night weather conditions, and whether it is raining.
        uv: (tuple): UV index, its description, and whether it is strong (>= 7).
        }

        :param delay: Days after today (0 = today, 1 = tomorrow, 2 = the day after).
        :return: A dictionary containing the daily weather details.
        """
        if self.cache.get(self.get_weather_day.__name__) is None:
            self.cache[self.get_weather_day.__name__] = {}
        if self.cache[self.get_weather_day.__name__].get(delay) is None:
            day = self.api.get_weather_prediction(3, self.lat, self.lon)['days'][delay]
            max_temp = round(day['temperatureMax']['value'])
            min_temp = round(day['temperatureMin']['value'])
            weather_day = day['daytime']['condition']['text']
            weather_night = day['nighttime']['condition']['text']
            uv = round(day['uvIndexMax'])

            self.cache[self.get_weather_day.__name__][delay] = {
                'temp': (min_temp, max_temp),
                'weather': (
                    weather_day,
                    weather_night,
                    self._is_rain(day['daytime']) or self._is_rain(day['nighttime'])
                ),
                'uv': (uv, self._get_uv_text(uv), uv >= 7)
            }

        return self.cache[self.get_weather_day.__name__][delay]

    def get_weather_day_text(self, delay = 0):
        """Formats the daily forecast for the given delay as a message (0 = today, 1 = tomorrow, ...)."""
        if self.cache.get(self.get_weather_day_text.__name__) is None:
            self.cache[self.get_weather_day_text.__name__] = {}
        if self.cache[self.get_weather_day_text.__name__].get(delay) is None:
            self.flush_cache(self.get_weather_day)
            weather = self.get_weather_day(delay)
            match delay:
                case 0:
                    delay_text = '今日'
                case 1:
                    delay_text = '明天'
                case 2:
                    delay_text = '后天'
                case _:
                    delay_text = f'{delay}天后'

            self.cache[self.get_weather_day_text.__name__][delay] = (
                    delay_text +
                    '天气:'
                    f'\n  城市: {self.city_name}'
                    f'\n  温度: {" - ".join(map(str, weather["temp"]))}℃'
                    f'\n  天气: 白天{weather["weather"][0]}, 晚上{weather["weather"][1]}'
                    f'\n  紫外线强度: {weather["uv"][1]}({weather["uv"][0]})' +
                    ('\n有雨, 出门注意带伞' if weather['weather'][2] else '') +
                    ('\n紫外线较强, 出门注意防晒' if weather['uv'][2] else '')
            )

        return self.cache[self.get_weather_day_text.__name__][delay]

    def get_weather_now(self) -> dict[str, tuple[time.struct_time] | tuple[int, int] | tuple[int] | tuple[str, bool]]:
        """
        Fetches the current weather information including temperature, humidity, weather conditions, and rain status.
        {
        time: (tuple): Data time in a structured format (converted to local time).
        temp: (tuple): Current temperature and feels like temperature.
        humidity: (tuple): Current humidity percentage.
        weather: (tuple): Current weather condition and whether it is raining.
        }

        :return: A dictionary containing current weather details.
        """
        if self.cache.get(self.get_weather_now.__name__) is None:
            response = self.api.get_weather(self.lat, self.lon)

            # 新版接口默认返回 UTC 时间, 展示前转成本地时区
            time_obs = self._local_datetime(response['validTime']).timetuple()
            temp = round(response['temperature']['value'])
            temp_feel = round(response['feelsLike']['value'])
            weather = response['condition']['text']
            humidity = round(response['humidity'] * 100)

            self.cache[self.get_weather_now.__name__] = {
                'time': (time_obs,),
                'temp': (temp, temp_feel),
                'weather': (weather, self._is_rain(response)),
                'humidity': (humidity,)
            }

        return self.cache[self.get_weather_now.__name__]

    def get_weather_now_text(self):
        if self.cache.get(self.get_weather_now_text.__name__) is None:
            self.flush_cache(self.get_weather_now)
            weather = self.get_weather_now()
            self.cache[self.get_weather_now_text.__name__] = (
                    '现在天气'
                    f'\n  城市: {self.city_name}'
                    f'\n  数据时间: {time.strftime("%H时%M分%S秒", weather["time"][0])}'
                    f'\n  温度: {weather["temp"][0]}℃'
                    f'\n  体感温度: {weather["temp"][1]}℃'
                    f'\n  天气: {weather["weather"][0]}'
                    f'\n  湿度: {weather["humidity"][0]}%' +
                    ('\n现在有雨, 出门注意带伞' if weather['weather'][1] else '')
            )
        return self.cache[self.get_weather_now_text.__name__]

    @staticmethod
    def _local_datetime(value: str) -> datetime.datetime:
        """
        解析新接口的 ISO 8601 时间(带 Z 或时区偏移), 统一转换为本地时区的 naive datetime.
        v1 接口默认 localTime=false 返回 UTC, 直接当本地时间展示会差一个时区.
        """
        return datetime.datetime.fromisoformat(value).astimezone().replace(tzinfo=None)

    @staticmethod
    def _is_rain(period: dict) -> bool:
        """
        判断预报时段是否有降水(雨).
        新版接口用 precipitation.type 代码描述降水类型, 天气文本作为补充判断.
        """
        if period.get('precipitation', {}).get('type') in ('rain', 'mixed', 'ice'):
            return True
        return '雨' in period.get('condition', {}).get('text', '')

    @staticmethod
    def _parse_common_weather_data(raw_data: list, data_type: str) -> pandas.DataFrame:
        """
        通用天气数据解析函数（适配hourly/daily数据）
        :param raw_data: 原始接口数据（hours/days列表）
        :param data_type: 数据类型（'hourly'/'daily'）
        :return: 标准化DataFrame
        """
        if not raw_data:
            raise ValueError("没有可用的天气数据")

        data_list = []
        for item in raw_data:
            row = {}
            if data_type == 'hourly':
                # 逐小时数据: 新版接口字段为嵌套对象, 湿度和降水概率是 0-1 的小数
                row['time'] = WeatherCity._local_datetime(item['forecastTime'])
                row['temp'] = float(item['temperature']['value'])
                row['humidity'] = float(item['humidity']) * 100
                row['pop'] = float(item['precipitation']['probability']) * 100
                row['icon'] = int(item['condition']['code'])
            elif data_type == 'daily':
                # 每日数据: 日期取预报开始时间(本地时区)的零点, 湿度取白天/夜间的平均值
                row['date'] = WeatherCity._local_datetime(item['forecastStartTime']).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
                row['temp_max'] = float(item['temperatureMax']['value'])
                row['temp_min'] = float(item['temperatureMin']['value'])
                row['humidity'] = (
                        (float(item['daytime']['humidity']) + float(item['nighttime']['humidity'])) / 2 * 100
                )
                row['precip'] = (
                        float(item['daytime']['precipitation']['amount']['value']) +
                        float(item['nighttime']['precipitation']['amount']['value'])
                )
                row['uv_index'] = round(float(item['uvIndexMax']))
                row['icon_day'] = int(item['daytime']['condition']['code'])

            data_list.append(row)

        return pandas.DataFrame(data_list)

    @staticmethod
    def _get_uv_text(uv_index: int) -> str:
        """紫外线强度指数转文字描述（通用逻辑）"""
        match uv_index:
            case _ if uv_index in range(0, 3):
                return '最弱'
            case _ if uv_index in range(3, 5):
                return '弱'
            case _ if uv_index in range(5, 7):
                return '中等'
            case _ if uv_index in range(7, 10):
                return '强'
            case _:
                return '极强'

    @staticmethod
    def _add_weather_icon(
            fig: matplotlib.pyplot.Figure,
            raw_x_pos: float,  # 原始数据点的 x 坐标(matplotlib 日期数值)
            xlim: tuple,  # 当前 x 轴范围 (x_min, x_max)
            icon_y_pos: float,  # 图标在 figure 中的 y 位置
            icon_code: int,
            api
    ) -> None:
        """
        在图表上方叠加天气图标.

        - fig: 目标 Figure
        - raw_x_pos: 数据点的原始 x 坐标(matplotlib 日期数值)
        - xlim: 当前 x 轴范围 (x_min, x_max), 用于换算图标的相对位置
        - icon_y_pos: 图标在 figure 中的 y 位置
        - icon_code: 和风天气图标代码
        - api: 提供 get_icon() 的 WeatherAPI 实例
        """
        try:
            icon_bytes = api.get_icon(icon_code)
            icon_img = PIL.Image.open(io.BytesIO(icon_bytes))

            # 计算图标x轴的相对位置（核心公式，使用传入的xlim）
            adjusted_x_pos = (raw_x_pos - xlim[0]) / (xlim[1] - xlim[0]) * 0.91 + 0.023

            # 创建图标子图（使用新的位置和尺寸）
            ax_icon = fig.add_axes((
                adjusted_x_pos,  # 计算后的x位置
                icon_y_pos,  # 传入的y位置
                0.04,  # 宽度（缩小）
                0.04  # 高度（缩小）
            ), anchor='C')

            ax_icon.imshow(icon_img, interpolation='nearest')
            ax_icon.axis('off')
            icon_img.close()
        except Exception as e:
            LOG.WAR(f"加载天气图标失败：{e}")

    @staticmethod
    def _save_figure_to_binary(fig: matplotlib.pyplot.Figure) -> bytes:
        """通用图表保存为二进制函数（复用图片存储逻辑）"""
        buffer = io.BytesIO()
        fig.savefig(
            buffer,
            format='png',
            dpi=300,
            bbox_inches='tight',
            pad_inches=0.1
        )
        buffer.seek(0)
        png_binary = buffer.getvalue()
        buffer.close()
        matplotlib.pyplot.close(fig)
        return png_binary

    def get_weather_daily(self):
        """生成7天天气预报图表（包含图标、温湿度、降水量、紫外线）"""
        if self.cache.get(self.get_weather_daily.__name__) is None:
            # 1. 数据获取与解析（调用通用解析函数）
            raw_daily_data = self.api.get_weather_prediction(7, self.lat, self.lon)['days']
            data = self._parse_common_weather_data(raw_daily_data, data_type='daily')

            # 2. 处理紫外线文字描述（调用通用转换函数）
            data['uv_text'] = data['uv_index'].apply(self._get_uv_text)

            # 3. 创建基础画布（复用布局逻辑，调整尺寸适配7天数据）
            fig, ax1 = matplotlib.pyplot.subplots(figsize=(14, 8))
            matplotlib.pyplot.subplots_adjust(top=0.85, bottom=0.15, left=0.08, right=0.92)

            # 设置标题
            ax1.set_title(self.city_name, fontsize=14, pad=10)
            fig.suptitle('未来7天天气趋势', fontsize=16, y=0.98)
            ax1.set_xlabel('日期', fontsize=12, labelpad=10)
            ax1.xaxis.set_major_locator(matplotlib.dates.DayLocator(interval=1))
            ax1.xaxis.set_major_formatter(matplotlib.dates.DateFormatter('%d日'))

            # 4. 绘制主轴：温度范围（最高温/最低温）
            dates = data['date']  # 真实日期数据
            width = 0.35  # 柱状图宽度（天数）

            # 计算全局温度极值（含所有最高温和最低温）
            all_temps = pandas.concat([data['temp_max'], data['temp_min']])
            global_min = all_temps.min()  # 所有温度中的最小值（可能为负）
            global_max = all_temps.max()  # 所有温度中的最大值

            # 设置y轴范围（预留缓冲，确保所有温度都在范围内）
            buffer = 2  # 上下缓冲值（℃）
            ax1.set_ylim(
                bottom=global_min - buffer,  # 下限：比最低温度还低一点
                top=global_max + 5  # 上限：比最高温度高5℃（避免碰图标）
            )

            # 最高温（红色柱状）：从y轴下限向上延伸到最高温
            ax1.bar(
                dates + pandas.Timedelta(days=width / 2),  # 右偏位置
                height=data['temp_max'] - (global_min - buffer),  # 高度=最高温 - y轴下限（确保为正）
                bottom=global_min - buffer,  # 底部从y轴下限开始
                width=width,
                color='tab:red',
                alpha=0.7,
                label='最高温'
            )

            # 最低温（蓝色柱状）：从y轴下限向上延伸到最低温
            ax1.bar(
                dates - pandas.Timedelta(days=width / 2),  # 左偏位置
                height=data['temp_min'] - (global_min - buffer),  # 高度=最低温 - y轴下限（即使最低温为负，此处也为正）
                bottom=global_min - buffer,  # 底部从y轴下限开始
                width=width,
                color='tab:blue',
                alpha=0.7,
                label='最低温'
            )

            # 温度数值标注
            for i, (max_t, min_t) in enumerate(zip(data['temp_max'], data['temp_min'])):
                ax1.text(dates[i] + pandas.Timedelta(days=width / 2), max_t + 0.3, f'{max_t:.0f}°C', ha='center',
                         fontsize=9, color='tab:red')
                ax1.text(dates[i] - pandas.Timedelta(days=width / 2), min_t + 0.3, f'{min_t:.0f}°C', ha='center',
                         fontsize=9, color='tab:blue')

            # 5. 创建副轴1：湿度（折线图）
            ax2 = ax1.twinx()
            ax2.plot(dates, data['humidity'], color='tab:green', marker='s',
                     linestyle='-', linewidth=2, label='湿度', alpha=0.8)
            ax2.set_ylabel('湿度 (%) / 降水量 (mm)', fontsize=12, labelpad=10)
            ax2.tick_params(axis='y', labelcolor='tab:green')
            ax2.set_ylim(0, 110)  # 湿度最大100%

            # 湿度数值标注
            for i, hum in enumerate(data['humidity']):
                ax2.text(dates[i], hum + 3, f'{hum:.0f}%', ha='center', fontsize=9, color='tab:green')

            # 6. 创建副轴2：降水量（柱状图）
            ax3 = ax1.twinx()
            ax3.spines['right'].set_position(('outward', 60))  # 偏移避免与ax2重叠
            ax3.bar(dates, data['precip'], width=0.2, color='tab:cyan', alpha=0.6, label='降水量')
            ax3.tick_params(axis='y', labelcolor='tab:cyan')
            ax3.set_ylim(0, max(data['precip'].max() * 1.5, 5))  # 适配无降水场景

            # 降水量数值标注（无降水显示"无"）
            for i, prec in enumerate(data['precip']):
                text = f'{prec:.1f}mm' if prec > 0 else '无'
                ax3.text(
                    dates[i],
                    prec + 0.1,
                    text,
                    ha='center',
                    fontsize=13,
                    color='tab:cyan',
                    path_effects=[
                        matplotlib.patheffects.Stroke(linewidth=1.5, foreground='black'),  # 黑色边框
                        matplotlib.patheffects.Normal()  # 原始文字颜色
                    ]
                )

            # 7. 添加紫外线强度标注（文本形式）
            # 先获取y轴范围（确保在绘制完温度柱后获取，此时y轴范围已确定）
            ylim = ax1.get_ylim()  # 格式：(y_min, y_max)，包含所有温度的范围
            # 计算紫外线标注的基础位置（占y轴总高度的70%，可根据需要调整）
            # 确保在柱子上方且远离顶部图标（假设图标在85%高度以上）
            uv_base_ratio = 0.7  # 基础比例（70%高度）
            uv_text_offset = 0.05  # 文字间的垂直偏移比例

            # 计算具体y坐标
            uv_label_y = ylim[0] + (ylim[1] - ylim[0]) * uv_base_ratio  # “紫外线”文字位置
            uv_value_y = ylim[0] + (ylim[1] - ylim[0]) * (uv_base_ratio - uv_text_offset)  # 强度文字位置

            for i, (uv_text, uv_idx) in enumerate(zip(data['uv_text'], data['uv_index'])):
                # 根据紫外线强度设置文字颜色
                color = 'green' if uv_idx < 3 else 'orange' if uv_idx < 7 else 'red'

                # 强度文字（如“中等”“强”）
                ax1.text(
                    dates[i], uv_value_y, uv_text,
                    ha='center', fontsize=13, color=color, fontweight='bold'
                )
                # “紫外线”标签文字
                ax1.text(
                    dates[i], uv_label_y, f'紫外线',
                    ha='center', fontsize=13, color=color, fontweight='bold'
                )

            # 8. 添加天气图标（调用通用图标函数）
            # 1. 获取x轴范围和图标y位置（在绘制图标前定义）
            xlim = ax1.get_xlim()  # x轴范围 (x_min, x_max)
            icon_y_pos = 0.80  # 图标y轴位置（可根据图表调整）

            # 使用真实日期作为x轴位置(需转成 matplotlib 的日期数值, 与 xlim 同量纲)
            for i, (date, icon_code) in enumerate(zip(data['date'], data['icon_day'])):
                raw_x_pos = matplotlib.dates.date2num(dates[i])  # 使用真实日期
                self._add_weather_icon(
                    fig=fig,
                    raw_x_pos=raw_x_pos,
                    xlim=xlim,
                    icon_y_pos=icon_y_pos,
                    icon_code=icon_code,
                    api=self.api
                )

            # 9. 合并图例（适配三个轴的图例）
            lines1, labels1 = ax1.get_legend_handles_labels()
            lines2, labels2 = ax2.get_legend_handles_labels()
            lines3, labels3 = ax3.get_legend_handles_labels()
            ax1.legend(
                lines1 + lines2 + lines3,
                labels1 + labels2 + labels3,
                loc='upper right',  # 锚点为右上角
                bbox_to_anchor=(1.05, 1.2),  # 向右偏移5%，向上偏移20%（完全在图像外上方）
                fontsize=10,
                ncol=1
            )

            # 10. 保存为二进制（调用通用保存函数）
            self.cache[self.get_weather_daily.__name__] = self._save_figure_to_binary(fig)
        return self.cache[self.get_weather_daily.__name__]

    def get_weather_hourly(self):
        """生成包含温度、湿度、降水概率和天气图标的24小时折线图"""
        if self.cache.get(self.get_weather_hourly.__name__) is None:
            # 1. 数据获取与解析（复用通用解析函数）
            hourly_raw_data = self.api.get_weather_prediction(24, self.lat, self.lon, True)['hours']
            data = self._parse_common_weather_data(hourly_raw_data, data_type='hourly')

            # 2. 温度轴范围计算（保留原逻辑，适配小时级数据）
            temp_data = data['temp']
            mean_temp = temp_data.mean()
            max_temp = temp_data.max()
            min_temp = temp_data.min()
            max_deviation = max(max_temp - mean_temp, mean_temp - min_temp)
            temp_upper = mean_temp + max_deviation + 1
            temp_lower = mean_temp - max_deviation - 1

            # 确保温度轴范围合理
            if temp_upper <= temp_lower:
                temp_upper = mean_temp + 1
                temp_lower = mean_temp - 1

            # 3. 创建画布和主轴（保留原布局，复用通用样式逻辑）
            fig, ax1 = matplotlib.pyplot.subplots(figsize=(16, 10))
            matplotlib.pyplot.subplots_adjust(top=0.85)
            ax1.set_title(self.city_name, fontsize=14, pad=10)

            # 小时级时间刻度设置
            ax1.xaxis.set_major_locator(matplotlib.dates.HourLocator(interval=1))
            ax1.xaxis.set_major_formatter(matplotlib.dates.DateFormatter('%H点'))

            # 4. 绘制温度折线（主纵轴，保留原样式）
            color1 = 'tab:red'
            ax1.set_xlabel('时间', fontsize=12, labelpad=10)
            ax1.set_ylabel('温度 (°C)', color=color1, fontsize=12, labelpad=10)
            ax1.plot(data['time'], data['temp'], color=color1, marker='o',
                     linestyle='-', label='温度', linewidth=2)
            ax1.tick_params(axis='y', labelcolor=color1)
            ax1.set_ylim(temp_lower, temp_upper)

            # 温度数值标注（保留原偏移逻辑）
            for i, (x, y) in enumerate(zip(data['time'], data['temp'])):
                prev_diff = data['temp'][i - 1] - y if i > 0 else 0
                next_diff = data['temp'][i + 1] - y if i < len(data['temp']) - 1 else 0
                offset = max(prev_diff, next_diff)
                ax1.text(
                    x, y + (0.125 if offset == 0 else offset / 3),
                    f'{y:.0f}°C', color=color1, fontsize=9, ha='center'
                )

            # 5. 创建副纵轴（湿度和降水概率，保留原逻辑）
            color2 = 'tab:blue'
            ax2 = ax1.twinx()
            ax2.set_ylabel('湿度 / 降水概率 (%)', color=color2, fontsize=12, labelpad=10)

            # 湿度折线
            ax2.plot(
                data['time'], data['humidity'], color=color2, marker='s',
                linestyle='--', label='湿度', linewidth=2, alpha=0.7
            )
            for x, y in zip(data['time'], data['humidity']):
                ax2.text(x, y + 3, f'{y:.0f}%', color=color2, fontsize=9, ha='center')

            # 降水概率折线
            ax2.plot(
                data['time'], data['pop'], color='tab:green', marker='^',
                linestyle='-.', label='降水概率', linewidth=2, alpha=0.7
            )
            for x, y in zip(data['time'], data['pop']):
                ax2.text(x, y + 3, f'{y:.0f}%', color='tab:green', fontsize=9, ha='center')

            ax2.tick_params(axis='y', labelcolor=color2)
            ax2.set_ylim(0, 110)

            # 6. 合并图例（保留原位置）
            lines1, labels1 = ax1.get_legend_handles_labels()
            lines2, labels2 = ax2.get_legend_handles_labels()
            ax1.legend(
                lines1 + lines2, labels1 + labels2,
                loc='upper right', bbox_to_anchor=(1, 1.1), fontsize=10
            )

            # 7. 添加天气图标（复用通用图标函数）
            # 1. 获取x轴范围和图标y位置（在绘制图标前定义）
            xlim = ax1.get_xlim()  # x轴范围 (x_min, x_max)
            icon_y_pos = 0.82  # 图标y轴位置（可根据图表调整）

            # 2. 遍历数据，调用通用图标函数
            for i, (time, icon_code) in enumerate(zip(data['time'], data['icon'])):
                # 原始x坐标（时间的数值化结果）
                raw_x_pos = matplotlib.dates.date2num(time)

                # 传递所有必要参数
                self._add_weather_icon(
                    fig=fig,
                    raw_x_pos=raw_x_pos,
                    xlim=xlim,  # 传递x轴范围
                    icon_y_pos=icon_y_pos,  # 传递y位置
                    icon_code=icon_code,
                    api=self.api
                )

            # 8. 图表格式美化（保留原设置）
            fig.suptitle('未来24小时天气趋势', fontsize=16, y=0.98)
            ax1.grid(True, linestyle='--', alpha=0.5)
            matplotlib.pyplot.tight_layout()

            # 9. 保存为二进制（复用通用保存函数）
            self.cache[self.get_weather_hourly.__name__] = self._save_figure_to_binary(fig)
        return self.cache[self.get_weather_hourly.__name__]

    def get_minutely_rain_change(self) -> Optional[str]:
        """
        获取未来30分钟内的降水情况变化
        
        该方法以当前所处时段的降水状态为基准，检查未来30分钟内的降水情况是否会发生变化。
        如果30分钟内降水情况有改变，返回描述变化的字符串；
        如果上次通报的降水变化已消失，返回取消该预报的字符串；
        否则返回None。
        
        :return: 描述降水变化的字符串，或None表示无变化
        """
        name = self.get_minutely_rain_change.__name__
        if self.cache.get(name, SENTINEL) is SENTINEL:
            # 先占位缓存: 无变化/无数据时同样写入 None, 避免同城多群重复请求接口
            self.cache[name] = None
            # 获取分钟级预报数据(该接口仍要求 "经度,纬度" 顺序的坐标)
            response = self.api.get_weather_prediction_minutely((self.lon, self.lat))
            translation = {'snow': '下雪', 'rain': '下雨'}
            
            # 预报时间带时区(+08:00), 用同样带时区的本地当前时间比较, 避免 8 小时错位
            now = datetime.datetime.now().astimezone()
            # 计算30分钟后的时间
            future_time = now + datetime.timedelta(minutes=30)
            
            # 解析API返回的时间
            parsed: list[_Predict] = [
                {
                    'fxTime': datetime.datetime.fromisoformat(predict['fxTime']),
                    'status': translation[predict['type']] if float(predict['precip']) else None
                }
                for predict in response['minutely']
            ]

            # 基准取当前所处时段(fxTime <= now 的最后一条), 接口未返回过去时段时退回最早的一条
            past_indexes = [i for i, predict in enumerate(parsed) if predict['fxTime'] <= now]
            baseline_index = past_indexes[-1] if past_indexes else 0

            # 只保留基准之后、未来30分钟内的预报用于检测变化
            predicts = [
                predict for predict in parsed[baseline_index + 1:]
                if predict['fxTime'] <= future_time
            ]

            if not parsed or not predicts:
                LOG.WAR(f"No valid minutely rain data available for city {self.city_name}")
                return None

            nearest_status: Optional[str] = parsed[baseline_index]['status']

            # 首个与基准状态不同的预报, 即为降水情况发生变化的时间点
            predicted_data = next(
                (predict for predict in predicts if predict['status'] != nearest_status),
                None
            )
            # 上次通报的预报(目标状态, 预报时间)尚未兑现(基准状态与目标不一致)
            stale = self.predicted is not SENTINEL and nearest_status != self.predicted[0]

            if predicted_data is None:
                # 无变化: 上次预报尚未兑现时, 说明该变化已消失, 通报取消
                if not stale:
                    return None
                if self.predicted[0] is None:
                    canceled = f'停止{nearest_status}'
                else:
                    canceled = {'下雨': '降雨', '下雪': '降雪'}.get(self.predicted[0], self.predicted[0])
                self.predicted = SENTINEL
                self.cache[name] = f'根据天气预报, 刚才预报的{canceled}已取消.'
                return self.cache[name]

            forecast = (predicted_data['status'], predicted_data['fxTime'])
            output = '根据天气预报, '
            # 上次通报尚未兑现, 且本次预报的状态或时间与上次通报不一致时, 说明上次预报有误
            if stale and forecast != self.predicted:
                output += '刚才预报有误, '
            self.predicted = forecast
            # 计算时间差（分钟）, 不足1分钟按1分钟计, 避免出现"约0分钟后"
            time_diff = max(1, round((predicted_data['fxTime'] - now).total_seconds() / 60))
            output += f'约{time_diff}分钟后将会'
            output += ('停止' + nearest_status) if predicted_data['status'] is None else predicted_data['status']
            self.cache[name] = output + '.'
        return self.cache[name]

class WeatherCityManager(dict):
    """
    城市天气管理器，键为城市名，值为WeatherCity对象
    
    A manager class for handling multiple WeatherCity instances.
    It allows easy access to weather data for different cities.
    """
    
    def __getitem__(self, item: str) -> WeatherCity:
        """Get the WeatherCity instance for the specified city."""
        try:
            return super().__getitem__(item)
        except KeyError:
            self[item] = WeatherCity(item)
            return super().__getitem__(item)


LOG.INF('Loading weather modules...')

_groups = set(
    itertools.chain(
        *GROUP_OPTION_TABLE.get_all(
            'where city is not NULL',
            (),
            'city'
        )
    )
)
WEATHER_CITY_MANAGER = WeatherCityManager()
for city in _groups:
    try:
        WEATHER_CITY_MANAGER[city] = WeatherCity(city)
    except CityNotFound:
        for id, city in GROUP_OPTION_TABLE.get_all(
            'where city is not NULL',
            (),
            'id',
            'city'
        ):
            id = int(id)
            GroupMessage(
                f'未能找到此群默认城市 {city}, 已重置天气选项.',
                Group(id)
            ).send()
        GROUP_OPTION_TABLE.set(
            'where city = %s',
            city,
            **{
                'weather_notice': False,
                'city': None
            }
        )
        LOG.WAR(f'City {city} not found, reset weather option of groups.')

LOG.INF(
    'Loaded Weather modules:\n' +
    ',\n'.join(WEATHER_CITY_MANAGER)
)
