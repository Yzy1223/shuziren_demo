#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
腾讯云智能数智人音频驱动脚本
支持两种建流方式：
  1. AssetVirtualmanKey（形象资产ID）建流 —— 默认
  2. VirtualmanProjectId（数智人项目ID）建流 —— 当 AssetVirtualmanKey 为空时自动切换

支持三种流协议：
  - rtmp（默认）：标准 RTMP 推拉流
  - trtc：实时音视频 TRTC 协议
  - webrtc：低延迟 WebRTC 协议

ProtocolOption 可选配置（按协议场景）：
  - rtmp/webrtc：一般无需配置；如需自定义推流地址，配置 CssCustomPushUrl
  - trtc（调试）：TrtcUseExternalApp=false，可选填房间号
  - trtc（生产）：TrtcUseExternalApp=true，必填 TrtcAppId/TrtcUserSig/TrtcPrivateMapKey/房间号

依赖安装：
pip install requests websocket-client pydub uuid

使用步骤：
1. 在腾讯云数智人平台获取以下信息：
   - appkey
   - accesstoken
   - AssetVirtualmanKey（形象资产ID）或 VirtualmanProjectId（数智人项目ID）
2. 配置脚本中的参数（包括 protocol 和 protocol_option）
3. 运行脚本：python tencent_virtual_human_audio_driver.py
"""
import ssl
import os
import sys
import json
import time
import uuid
import base64
import hmac
import hashlib
import shutil
import webbrowser
import http.server
import functools
import queue
import re
from urllib.parse import quote, urlencode, urlparse, parse_qs
from typing import Dict, Optional, Tuple

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

import requests
import websocket
try:
    from pydub import AudioSegment
    from pydub.utils import mediainfo
except ModuleNotFoundError as e:
    AudioSegment = None
    mediainfo = None
    print(f"⚠️  pydub 音频依赖不可用，音频驱动模式将禁用: {e}")
import threading


# 自动查找并设置 ffmpeg 路径（解决 pydub 找不到 ffmpeg 的问题）
_ffmpeg_path = shutil.which('ffmpeg')
if _ffmpeg_path and AudioSegment is not None:
    AudioSegment.converter = _ffmpeg_path
    AudioSegment.ffmpeg = _ffmpeg_path
    AudioSegment.ffprobe = shutil.which('ffprobe') or _ffmpeg_path.replace('ffmpeg', 'ffprobe')

class TencentVirtualHuman:
    """腾讯云智能数智人音频驱动类"""
    
    def __init__(self, appkey: str, accesstoken: str, asset_virtualman_key: str = "", virtualman_project_id: str = "",
                 protocol: str = "rtmp", protocol_option: Optional[Dict] = None,
                 enable_heartbeat: bool = True, heartbeat_interval: float = 45.0,
                 llm_api_key: str = "", llm_model: str = "qwen-plus",
                 llm_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"):
        """
        初始化数智人驱动
        
        Args:
            appkey: 腾讯云数智人appkey
            accesstoken: 腾讯云数智人accesstoken
            asset_virtualman_key: 形象资产ID（默认建流方式）
            virtualman_project_id: 数智人项目ID（AssetVirtualmanKey为空时使用）
            protocol: 流协议，支持 "rtmp"（默认）、"trtc"、"webrtc"
            protocol_option: 协议自定义参数，dict 格式，支持以下字段：
                - TrtcUseExternalApp (bool): 是否使用外部TRTC AppId
                - TrtcAppId (str): TRTC应用ID（外部AppId时必填）
                - TrtcRoomId (int): TRTC数字房间号
                - TrtcStrRoomId (str): TRTC字符串房间号
                - TrtcAutoGenRoomIdType (int): 自动生成房间号类型，0=数字(默认)，1=字符串
                - TrtcUserSig (str): TRTC用户签名（外部AppId时必填）
                - TrtcUserId (str): 生成 TrtcUserSig 时使用的 userId（外部AppId时必填，建流时会复用此 userId）
                - TrtcPrivateMapKey (str): TRTC权限票据（外部AppId时必填，未开启高级权限填"dummy"）
                - CssCustomPushUrl (str): 自定义云直播推流地址（任何协议均可使用）
            enable_heartbeat: 是否启用应用层心跳保活 SEND_HEARTBEAT（默认 True）
                              云端规则：超过 10 分钟未收到任何驱动指令会自动断开会话
            heartbeat_interval: 心跳间隔秒数，腾讯云要求 30s < interval < 60s，默认 45s
        """
        self.appkey = appkey
        self.accesstoken = accesstoken
        self.asset_virtualman_key = asset_virtualman_key
        self.virtualman_project_id = virtualman_project_id
        self.protocol = protocol
        self.protocol_option = protocol_option
        self.llm_api_key = llm_api_key
        self.llm_model = llm_model
        self.llm_base_url = llm_base_url
        
        # API基础URL
        self.base_url = "https://gw.tvs.qq.com"
        
        # 会话信息
        self.session_id = None
        self.play_stream_addr = None

        # UserId 策略：
        #   - 场景四（TrtcUserSig 存在）时，必须复用生成 TrtcUserSig 时使用的 userId，否则云端校验不通过
        #   - 其他场景下，随机生成即可
        if protocol_option and isinstance(protocol_option, dict) and protocol_option.get("TrtcUserSig"):
            trtc_uid = protocol_option.get("TrtcUserId", "")
            if trtc_uid:
                self.user_id = trtc_uid
                print(f"🔑 检测到 TrtcUserSig，复用 TrtcUserId 作为建流 UserId: {self.user_id}")
            else:
                # 兜底：有 TrtcUserSig 却没传 TrtcUserId，给出警告并随机生成（大概率会失败）
                self.user_id = f"user_{int(time.time())}"
                print(f"⚠️  检测到 TrtcUserSig 但未提供 TrtcUserId！建流 UserId 将随机生成: {self.user_id}")
                print(f"   场景四（外部 TRTC AppId）要求 UserId 与生成 TrtcUserSig 时一致，请在 protocol_option 中补充 TrtcUserId")
        else:
            self.user_id = f"user_{int(time.time())}"
        
        # WebSocket连接
        self.ws = None
        self.ws_thread = None
        self.is_connected = False
        self.tempkey = True
        
        # 音频参数
        self.audio_seq = 0

        # ===== 心跳保活配置 =====
        # 启动开关
        self.enable_heartbeat = enable_heartbeat
        # 心跳间隔（秒）：腾讯云规则 30 < interval < 60，越界自动夹紧到 45
        if not (30.0 < float(heartbeat_interval) < 60.0):
            print(f"⚠️  心跳间隔 {heartbeat_interval}s 不在 (30, 60) 区间内，已回退为 45s")
            heartbeat_interval = 45.0
        self.heartbeat_interval = float(heartbeat_interval)

        # 线程同步：所有 ws.send 走统一出口 + 共享锁，避免心跳与业务互踩
        self._ws_send_lock = threading.Lock()
        self._hb_thread: Optional[threading.Thread] = None
        self._hb_stop = threading.Event()
        self._speak_status = None
        self._text_over_event = threading.Event()
        self._text_over_event.set()
        
    def _generate_signature(self, parameters: Dict[str, str]) -> str:
        """
        生成API签名
        
        Args:
            parameters: 参数字典（不包含signature）
            
        Returns:
            签名字符串
        """
        # 按字典序排序参数
        sorted_params = sorted(parameters.items())
        signing_content = '&'.join(f'{k}={v}' for k, v in sorted_params)
        
        # 计算HMAC-SHA256
        h = hmac.new(
            self.accesstoken.encode('utf-8'),
            signing_content.encode('utf-8'),
            hashlib.sha256
        )
        
        # Base64编码
        hash_in_base64 = base64.b64encode(h.digest()).decode('utf-8')
        
        # URL编码
        encode_sign = quote(hash_in_base64)
        
        return encode_sign
    
    def _generate_request_url(self, endpoint: str, parameters: Dict[str, str]) -> str:
        """
        生成带签名的请求URL
        
        Args:
            endpoint: API端点
            parameters: 参数字典
            
        Returns:
            完整的请求URL
        """
        # 添加时间戳
        timestamp = str(int(time.time()))
        parameters['timestamp'] = timestamp
        parameters['appkey'] = self.appkey
        
        # 生成签名
        signature = self._generate_signature(parameters)
        
        # 构建URL
        url = f"{self.base_url}{endpoint}?appkey={self.appkey}&timestamp={timestamp}"
        
        # 添加其他参数
        for key, value in parameters.items():
            if key not in ['appkey', 'timestamp', 'signature']:
                url += f"&{key}={value}"
        
        url += f"&signature={signature}"
        
        return url
    
    def create_session_by_asset(self) -> Tuple[bool, str]:
        """
        使用形象资产创建会话
        
        Returns:
            (是否成功, 错误信息)
        """
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/createsessionbyasset"
        
        # 生成请求ID
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                "AssetVirtualmanKey": self.asset_virtualman_key,
                "DriverType": 3,  #  3: 音频驱动+文本驱动
                "UserId": self.user_id,
                "Protocol": self.protocol,
                "ExtraInfo": {"AlphaChannelEnable":False},  # 开启Alpha通道（如果需要透明背景）
                "AnchorParam": {
                    "SilenceActionDisabled": False  #开启后，静默态数智人可保持无动作
                }
            }
        }
        
        # 注入 ProtocolOption（如果有配置）
        if self.protocol_option:
            payload["Payload"]["ProtocolOption"] = self.protocol_option
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            # 发送请求
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                
                if result.get("Header", {}).get("Code") == 0:
                    payload_data = result.get("Payload", {})
                    self.session_id = payload_data.get("SessionId")
                    self.play_stream_addr = payload_data.get("PlayStreamAddr")
                    
                    session_status = payload_data.get("SessionStatus")
                    
                    #if session_status == 1:
                    print(f"✅ 会话创建成功！")
                    print(f"   会话ID: {self.session_id}")
                    print(f"   播放地址: {self.play_stream_addr}")
                    #    return True, "会话创建成功"
                    print("回车",input("按回车键继续..."))
                    if session_status == 3:
                        print(f"⚠️  会话准备中，需要等待模型加载...")
                        return True, "会话准备中"
                    else:
                        return False, f"未知的会话状态: {session_status}"
                else:
                    error_msg = result.get("Header", {}).get("Message", "未知错误")
                    return False, f"API返回错误: {error_msg}"
            else:
                return False, f"HTTP请求失败: {response.status_code}"
                
        except Exception as e:
            return False, f"创建会话时发生异常: {str(e)}"
    
    def create_session_by_project(self) -> Tuple[bool, str]:
        """
        使用数智人项目ID创建会话
        
        Returns:
            (是否成功, 错误信息)
        """
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/createsession"
        
        # 生成请求ID
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                "VirtualmanProjectId": self.virtualman_project_id,
                "DriverType": 3,  # 3: 音频驱动
                "UserId": self.user_id,
                "Protocol": self.protocol,
                "ExtraInfo": {"AlphaChannelEnable":False}  # 开启Alpha通道（如果需要透明背景）
                
            }
        }
        
        # 注入 ProtocolOption（如果有配置）
        if self.protocol_option:
            payload["Payload"]["ProtocolOption"] = self.protocol_option
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            # 发送请求
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                
                if result.get("Header", {}).get("Code") == 0:
                    payload_data = result.get("Payload", {})
                    self.session_id = payload_data.get("SessionId")
                    self.play_stream_addr = payload_data.get("PlayStreamAddr")
                    
                    session_status = payload_data.get("SessionStatus")
                    
                    print(f"✅ 会话创建成功！（VirtualmanProjectId 建流）")
                    print(f"   会话ID: {self.session_id}")
                    print(f"   播放地址: {self.play_stream_addr}")
                    print("回车", input("按回车键继续..."))
                    if session_status == 3:
                        print(f"⚠️  会话准备中，需要等待模型加载...")
                        return True, "会话准备中"
                    elif session_status == 1:
                        return True, "会话已就绪"
                    else:
                        return False, f"未知的会话状态: {session_status}"
                else:
                    error_msg = result.get("Header", {}).get("Message", "未知错误")
                    return False, f"API返回错误: {error_msg}"
            else:
                return False, f"HTTP请求失败: {response.status_code}"
                
        except Exception as e:
            return False, f"创建会话时发生异常: {str(e)}"
    
    def create_session(self) -> Tuple[bool, str]:
        """
        统一建流入口：优先使用 AssetVirtualmanKey，为空时使用 VirtualmanProjectId
        
        Returns:
            (是否成功, 错误信息)
        """
        print(f"📡 流协议: {self.protocol}")
        if self.protocol_option:
            # 隐藏敏感字段（TrtcUserSig、TrtcPrivateMapKey）打印
            safe_option = {k: ("***" if k in ("TrtcUserSig", "TrtcPrivateMapKey") else v)
                          for k, v in self.protocol_option.items()}
            print(f"📡 ProtocolOption: {json.dumps(safe_option, ensure_ascii=False)}")
            # 额外打印 UserId 便于排查
            print(f"📡 建流 UserId: {self.user_id}")
        
        if self.asset_virtualman_key:
            print("🔧 使用 AssetVirtualmanKey 方式建流...")
            return self.create_session_by_asset()
        elif self.virtualman_project_id:
            print("🔧 使用 VirtualmanProjectId 方式建流...")
            return self.create_session_by_project()
        else:
            return False, "AssetVirtualmanKey 和 VirtualmanProjectId 均为空，无法建流"
    
    def query_session_status(self) -> Tuple[bool, str, Dict]:
        """
        查询会话状态
        
        Returns:
            (是否成功, 错误信息, 状态数据)
        """
        if not self.session_id:
            return False, "会话ID为空", {}
        
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/statsession"
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                "SessionId": self.session_id
            }
        }
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                
                if result.get("Header", {}).get("Code") == 0:
                    payload_data = result.get("Payload", {})
                    return True, "查询成功", payload_data
                else:
                    error_msg = result.get("Header", {}).get("Message", "未知错误")
                    return False, f"API返回错误: {error_msg}", {}
            else:
                return False, f"HTTP请求失败: {response.status_code}", {}
                
        except Exception as e:
            return False, f"查询会话状态时发生异常: {str(e)}", {}
    
    def start_session(self) -> Tuple[bool, str]:
        """
        开启会话
        
        Returns:
            (是否成功, 错误信息)
        """
        if not self.session_id:
            return False, "会话ID为空"
        
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/startsession"
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                "SessionId": self.session_id
            }
        }
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                
                if result.get("Header", {}).get("Code") == 0:
                    print("✅ 会话开启成功！")
                    return True, "会话开启成功"
                else:
                    error_msg = result.get("Header", {}).get("Message", "未知错误")
                    return False, f"API返回错误: {error_msg}"
            else:
                return False, f"HTTP请求失败: {response.status_code}"
                
        except Exception as e:
            return False, f"开启会话时发生异常: {str(e)}"
    
    def create_websocket_connection(self) -> Tuple[bool, str]:
        """
        创建WebSocket长连接通道
        
        Returns:
            (是否成功, 错误信息)
        """
        if not self.session_id:
            return False, "会话ID为空"
        
        # 生成WebSocket URL
        endpoint = "/v2/ws/ivh/interactdriver/interactdriverservice/commandchannel"
        
        parameters = {
            "requestid": self.session_id
        }
        
        ws_url = self._generate_request_url(endpoint, parameters)
        ws_url = ws_url.replace("https://", "wss://")
        
        print(f"🔗 正在连接WebSocket: {ws_url[:100]}...")
        
        try:
            # 创建WebSocket连接
            self.ws = websocket.WebSocketApp(
                ws_url,
                on_open=self._on_ws_open,
                on_message=self._on_ws_message,
                on_error=self._on_ws_error,
                on_close=self._on_ws_close
            )
            
            # 启动WebSocket线程（ping_interval 每20秒发一次心跳，ping_timeout 10秒超时）
            self.ws_thread = threading.Thread(
                target=self.ws.run_forever,
                kwargs={"ping_interval": 20,
                        "ping_timeout": 10,
                        "sslopt": {"cert_reqs": ssl.CERT_NONE}}
            )
            self.ws_thread.daemon = True
            self.ws_thread.start()
            
            # 等待连接建立
            for _ in range(30):  # 等待3秒
                if self.is_connected:
                    print("✅ WebSocket连接成功！")
                    # 建连成功后按开关启动心跳保活线程
                    self.start_heartbeat()
                    return True, "WebSocket连接成功"
                time.sleep(0.1)
            
            return False, "WebSocket连接超时"
            
        except Exception as e:
            return False, f"创建WebSocket连接时发生异常: {str(e)}"
    
    def _on_ws_open(self, ws):
        """WebSocket连接打开回调"""
        print("🔗 WebSocket连接已打开")
        self.is_connected = True
    
    def _on_ws_message(self, ws, message):
        """WebSocket消息接收回调"""
        try:
            data = json.loads(message)
            #print(f"📥 收到WebSocket消息: {json.dumps(data, ensure_ascii=False)[:200]}...")
            payload = data.get("Payload", {}) if isinstance(data, dict) else {}
            data_field = data.get("Data", {}) if isinstance(data, dict) else {}
            payload_data = payload.get("Data", {}) if isinstance(payload, dict) else {}
            speak_status = None
            if isinstance(data, dict):
                candidates = [
                    data.get("SpeakStatus"),
                    payload.get("SpeakStatus") if isinstance(payload, dict) else None,
                    data_field.get("SpeakStatus") if isinstance(data_field, dict) else None,
                    payload_data.get("SpeakStatus") if isinstance(payload_data, dict) else None,
                ]
                speak_status = next((item for item in candidates if item), None)
            if speak_status:
                self._speak_status = speak_status
                print(f"📣 播报状态: {speak_status}")
                if speak_status in ("TextOver", "AudioOver", "Silent"):
                    self._text_over_event.set()
                elif speak_status in ("TextStart", "WaitingTextStart", "AudioStart"):
                    self._text_over_event.clear()
        except:
            print(f"📥 收到WebSocket消息: {message[:200]}...")
        self.tempkey = True
    
    def _on_ws_error(self, ws, error):
        """WebSocket错误回调"""
        print(f"❌ WebSocket错误: {error}")
        self.is_connected = False
    
    def _on_ws_close(self, ws, close_status_code, close_msg):
        """WebSocket关闭回调"""
        print(f"🔒 WebSocket连接关闭: code={close_status_code}, msg={close_msg}")
        self.is_connected = False
        # 连接断开时，立即通知心跳线程退出循环，避免空转
        self._hb_stop.set()

    # ================================================================
    # 统一 WebSocket 发送出口
    # ---------------------------------------------------------------
    # 所有对 self.ws.send() 的调用都必须走 _ws_send_json()，内部用
    # self._ws_send_lock 做互斥，保证：
    #   - 心跳线程 与 业务线程（音频分包 / 文本驱动 / 关闭）不会交织发送
    #   - 同一时刻只有一帧 JSON 被 socket.send 写入
    # 对于音频分包这种"大批量逐包发送"，外层循环每次都调用 _ws_send_json，
    # 单包持有锁时间极短（< 1ms），心跳能在两包之间插队，无明显卡顿。
    # ================================================================
    def _ws_send_json(self, payload: Dict) -> Tuple[bool, str]:
        """
        线程安全地发送一条 JSON 指令到 WebSocket。
        所有业务（音频/文本/心跳/关闭）都必须走这个出口。
        """
        if not self.is_connected or not self.ws:
            return False, "WebSocket未连接"
        try:
            data = json.dumps(payload, ensure_ascii=False)
        except Exception as e:
            return False, f"序列化失败: {str(e)}"
        with self._ws_send_lock:
            # 双检：拿到锁后再确认一次连接状态（可能刚刚断开）
            if not self.is_connected or not self.ws:
                return False, "WebSocket未连接"
            try:
                self.ws.send(data)
                return True, "ok"
            except Exception as e:
                return False, f"ws.send 异常: {str(e)}"

    # ================================================================
    # 应用层心跳 SEND_HEARTBEAT
    # 文档: https://cloud.tencent.com/document/product/1240/100400
    #   - Command: "SEND_HEARTBEAT"
    #   - Data.Text: "PING"
    #   - 间隔要求: 30s < interval < 60s
    #   - 作用: 会话续期；10 分钟无驱动指令云端会断开
    # ================================================================
    def _build_heartbeat_payload(self) -> Dict:
        return {
            "Header": {},
            "Payload": {
                "ReqId": str(uuid.uuid4()).replace('-', ''),
                "SessionId": self.session_id,
                "Command": "SEND_HEARTBEAT",
                "Data": {
                    "Text": "PING"
                }
            }
        }

    def send_heartbeat_once(self) -> Tuple[bool, str]:
        """
        主动发送一次心跳（也可供外部手动调用）。
        """
        if not self.session_id:
            return False, "会话ID为空，无法发送心跳"
        ok, msg = self._ws_send_json(self._build_heartbeat_payload())
        if ok:
            print(f"💓 心跳已发送 (SEND_HEARTBEAT PING) session={self.session_id}")
        else:
            print(f"⚠️  心跳发送失败: {msg}")
        return ok, msg

    def _heartbeat_loop(self):
        """
        心跳后台线程主循环。使用 Event.wait() 以便被外部快速唤醒退出。
        """
        # 首次发送前先等一个间隔，避免刚建连就和首个业务请求抢出口
        while not self._hb_stop.is_set():
            # wait 返回 True 表示被 set()，应退出
            if self._hb_stop.wait(timeout=self.heartbeat_interval):
                break
            if not self.is_connected or not self.ws:
                # 断开就退出，等重连后由 start_heartbeat() 重新拉起
                print("💤 心跳线程检测到 WebSocket 已断开，退出")
                break
            try:
                self.send_heartbeat_once()
            except Exception as e:
                print(f"⚠️  心跳线程异常: {str(e)}")
        print("🛑 心跳线程已停止")

    def start_heartbeat(self) -> bool:
        """
        启动心跳保活线程。由 enable_heartbeat 开关控制。
        - 仅在 WebSocket 已连通且未在运行时启动
        - 线程为 daemon，主进程退出自动回收
        - 通过 _ws_send_lock 与业务请求互斥，不会冲突
        """
        if not self.enable_heartbeat:
            print("ℹ️  心跳保活开关已关闭（enable_heartbeat=False），跳过启动")
            return False
        if not self.is_connected:
            print("⚠️  WebSocket 未连接，暂不启动心跳")
            return False
        if self._hb_thread and self._hb_thread.is_alive():
            print("ℹ️  心跳线程已在运行，跳过重复启动")
            return True

        self._hb_stop.clear()
        self._hb_thread = threading.Thread(
            target=self._heartbeat_loop,
            name="ivh-heartbeat",
            daemon=True
        )
        self._hb_thread.start()
        print(f"✅ 心跳线程已启动，间隔 {self.heartbeat_interval}s (SEND_HEARTBEAT)")
        return True

    def stop_heartbeat(self, join_timeout: float = 2.0):
        """
        停止心跳线程（通常不需要手动调用；close_session/ws_close 会自动触发）。
        """
        self._hb_stop.set()
        t = self._hb_thread
        if t and t.is_alive():
            try:
                t.join(timeout=join_timeout)
            except Exception:
                pass
        self._hb_thread = None

    def convert_audio_to_pcm(self, audio_file_path: str) -> Optional[bytes]:
        """
        转换音频文件为PCM格式
        
        Args:
            audio_file_path: 音频文件路径
            
        Returns:
            PCM格式的音频数据
        """
        if AudioSegment is None:
            print("❌ pydub 音频依赖不可用，当前 Python 环境无法使用音频驱动模式")
            return None

        try:
            # 使用pydub加载音频文件
            audio = AudioSegment.from_file(audio_file_path)
            
            # 转换为单声道、16kHz、16bit PCM
            audio = audio.set_channels(1)  # 单声道
            audio = audio.set_frame_rate(16000)  # 16kHz
            audio = audio.set_sample_width(2)  # 16bit
            
            # 导出为PCM格式
            pcm_data = audio.raw_data
            
            print(f"✅ 音频转换成功: {len(pcm_data)} bytes")
            return pcm_data
            
        except Exception as e:
            print(f"❌ 音频转换失败: {str(e)}")
            return None
    
    def send_audio_drive(self, pcm_data: bytes, audio_duration_ms: int = 160) -> Tuple[bool, str]:
        """
        发送音频驱动指令
        
        Args:
            pcm_data: PCM格式的音频数据
            audio_duration_ms: 每个音频包的时长（毫秒）
            
        Returns:
            (是否成功, 错误信息)
        """
        if not self.is_connected or not self.ws:
            return False, "WebSocket未连接"
        
        if not self.session_id:
            return False, "会话ID为空"
        
        # 计算每个包的大小（160ms = 5120 bytes）
        bytes_per_packet = 5120  # 160ms * 16000Hz * 2bytes / 1000
        
        # 分割音频数据
        total_packets = len(pcm_data) // bytes_per_packet
        if len(pcm_data) % bytes_per_packet != 0:
            total_packets += 1
        
        print(f"📤 准备发送音频: {len(pcm_data)} bytes, {total_packets}个包")
        
        # 生成请求ID
        req_id = str(uuid.uuid4()).replace('-', '')
        
        try:
            # 发送前6个包（快速发送）
            for seq in range(1, min(7, total_packets + 1)):
                start_idx = (seq - 1) * bytes_per_packet
                end_idx = min(seq * bytes_per_packet, len(pcm_data))
                packet_data = pcm_data[start_idx:end_idx]
                
                # Base64编码
                audio_base64 = base64.b64encode(packet_data).decode('utf-8')
                
                # 构建驱动指令
                drive_cmd = {
                    "Header": {},
                    "Payload": {
                        "ReqId": req_id,
                        "SessionId": self.session_id,
                        "Command": "SEND_AUDIO",
                        "Data": {
                            "Audio": audio_base64,
                            "Seq": seq,
                            "IsFinal": False
                        }
                    }
                }
                
                # 发送指令（统一出口，与心跳互斥）
                ok, err = self._ws_send_json(drive_cmd)
                if not ok:
                    return False, f"发送第 {seq} 包失败: {err}"
                print(f"  发送音频包 {seq}/{total_packets} ({len(packet_data)} bytes)")
                
                # 前6个包快速发送，不需要间隔
                if seq < 6:
                    time.sleep(0.001)  # 微小延迟
            
            # 发送后续包（间隔120ms）
            for seq in range(7, total_packets + 1):
                start_idx = (seq - 1) * bytes_per_packet
                end_idx = min(seq * bytes_per_packet, len(pcm_data))
                packet_data = pcm_data[start_idx:end_idx]
                
                # Base64编码
                audio_base64 = base64.b64encode(packet_data).decode('utf-8')
                
                # 构建驱动指令
                drive_cmd = {
                    "Header": {},
                    "Payload": {
                        "ReqId": req_id,
                        "SessionId": self.session_id,
                        "Command": "SEND_AUDIO",
                        "Data": {
                            "Audio": audio_base64,
                            "Seq": seq,
                            "IsFinal": False
                        }
                    }
                }
                
                # 发送指令（统一出口，与心跳互斥）
                ok, err = self._ws_send_json(drive_cmd)
                if not ok:
                    return False, f"发送第 {seq} 包失败: {err}"
                print(f"  发送音频包 {seq}/{total_packets} ({len(packet_data)} bytes)")
                
                # 间隔120ms
                time.sleep(0.12)
            
            # 发送结束包
            final_cmd = {
                "Header": {},
                "Payload": {
                    "ReqId": req_id,
                    "SessionId": self.session_id,
                    "Command": "SEND_AUDIO",
                    "Data": {
                        "Audio": "",  # 空字符串
                        "Seq": total_packets + 1,
                        "IsFinal": True
                    }
                }
            }
            
            ok, err = self._ws_send_json(final_cmd)
            if not ok:
                return False, f"发送结束包失败: {err}"
            print("✅ 音频驱动发送完成！")
            return True, "音频驱动发送成功"

        except Exception as e:
            return False, f"发送音频驱动时发生异常: {str(e)}"

    def send_text_drive(self, text: str, chat_round_id: str = "test-session-1",
                        chat_command: Optional[str] = None,
                        interrupt: Optional[bool] = None) -> Tuple[bool, str]:
        """
        发送文本驱动指令
        
        Args:
            text: 要驱动数智人说的文本内容
            
        Returns:
            (是否成功, 错误信息)
        """
        if not self.is_connected or not self.ws:
            return False, "WebSocket未连接"
        
        if not self.session_id:
            return False, "会话ID为空"
        
        # 生成请求ID
        req_id = str(uuid.uuid4()).replace('-', '')
        
        try:
            data = {
                "Text": text
            }
            if chat_round_id:
                data["ChatRoundId"] = chat_round_id
            if chat_command:
                data["ChatCommand"] = chat_command
            if interrupt is not None:
                data["Interrupt"] = interrupt

            drive_cmd = {
                "Header": {},
                "Payload": {
                    "ReqId": req_id,
                    "SessionId": self.session_id,
                    "Command": "SEND_TEXT",  # 发送文本
                    "Data": data
                }
            }
        
            self._text_over_event.clear()

            # 发送指令（统一出口，与心跳互斥）
            ok, err = self._ws_send_json(drive_cmd)
            if not ok:
                self._text_over_event.set()
                return False, f"文本驱动发送失败: {err}"
            print(f"✅ 文本驱动发送成功: {text}")
            return True, "文本驱动发送成功"

        except Exception as e:
            return False, f"发送文本驱动时发生异常: {str(e)}"

    def interrupt_current_text(self) -> Tuple[bool, str]:
        """
        Interrupt the current text playback and let the avatar return to silence.
        Official SEND_TEXT behavior: empty Text + Interrupt=true interrupts playback.
        """
        return self.send_text_drive(
            text="",
            chat_round_id=None,
            chat_command=None,
            interrupt=True
        )

    @staticmethod
    def split_script_by_punctuation(script_text: str, max_chars: int = 180) -> list:
        """
        Split a script into speakable chunks. Primary boundaries are full stop,
        semicolon, question/exclamation marks, and em dash.
        """
        text = re.sub(r"\s+", "", script_text or "")
        if not text:
            return []

        chunks = []
        buf = []
        i = 0
        while i < len(text):
            ch = text[i]
            buf.append(ch)

            is_boundary = ch in "。；;！？?!"
            if ch == "—":
                while i + 1 < len(text) and text[i + 1] == "—":
                    i += 1
                    buf.append(text[i])
                is_boundary = True

            if is_boundary or len(buf) >= max_chars:
                chunk = "".join(buf).strip()
                if chunk:
                    chunks.append(chunk)
                buf = []
            i += 1

        tail = "".join(buf).strip()
        if tail:
            chunks.append(tail)
        return chunks

    def ask_bailian_llm(self, question: str) -> Tuple[bool, str]:
        """
        Ask Bailian/DashScope OpenAI-compatible Chat Completions API.
        Returns (ok, answer_or_error).
        """
        if not self.llm_api_key:
            return False, "未配置百炼 API Key"

        payload = {
            "model": self.llm_model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "你是一个正在直播讲解的中文数智人。"
                        "回答用户问题时要自然、口语化、准确。"
                        "控制在120字以内，除非用户明确要求详细展开。"
                    )
                },
                {
                    "role": "user",
                    "content": question
                }
            ],
            "temperature": 0.7,
            "max_tokens": 500
        }
        headers = {
            "Authorization": f"Bearer {self.llm_api_key}",
            "Content-Type": "application/json"
        }

        try:
            response = requests.post(
                self.llm_base_url,
                json=payload,
                headers=headers,
                timeout=45
            )
            if response.status_code != 200:
                return False, f"百炼 API 请求失败: HTTP {response.status_code}, {response.text[:200]}"

            result = response.json()
            choices = result.get("choices") or []
            if not choices:
                return False, f"百炼 API 未返回回答: {json.dumps(result, ensure_ascii=False)[:200]}"

            answer = choices[0].get("message", {}).get("content", "").strip()
            if not answer:
                return False, "百炼 API 返回空回答"
            return True, answer
        except Exception as e:
            return False, f"调用百炼 API 异常: {str(e)}"

    def run_scripted_interrupt_loop(self,
                                    script_lines: Optional[list] = None,
                                    script_interval: float = 0.0,
                                    agent_cooldown_seconds: float = 0.0,
                                    script_max_wait_seconds: float = 120.0,
                                    agent_max_wait_seconds: float = 60.0):
        """
        Keep the avatar speaking preset lines. Console input is queued and answered
        between script chunks by the configured LLM API.
        """
        if script_lines is None:
            script_text = (
                "昆明，这座被誉为“春城”与“花都”的高原之城，坐落于云贵高原中部，南濒滇池，三面环山。"
                "在滇池这个“天然空调”的调节下，年平均气温约15℃，冬无严寒，夏无酷暑，年均日照超2200小时——"
                "“天气常如二三月，花枝不断四时春”便是对它最贴切的写照。"
                "作为国家首批24座历史文化名城之一，昆明拥有3万年人类活动史与3000余年滇池文明史。"
                "漫步城中，圆通寺的梵音、金马碧鸡坊的传说、南强街的烟火、云南陆军讲武堂的铮铮铁骨，无不诉说着这座城市的深厚底蕴。"
                "而“一池翠湖水，半部昆明史”的翠湖，周边聚集了云南陆军讲武堂、朱德旧居、云南起义纪念馆等21座博物馆，是触摸春城千年肌理的最佳“历史课堂”。"
                "昆明的自然风光同样令人心驰神往。"
                "云南最大的淡水湖——滇池，浩渺如海，湖光山色交相辉映；"
                "形似“睡美人”的西山静卧湖畔，登顶龙门石窟，可俯瞰滇池全景与城市风貌；"
                "世界自然遗产石林，以2.7亿年时光雕琢的喀斯特奇观被誉为“天下第一奇观”。"
                "四季不败的鲜花是这座城市最浪漫的底色——"
                "春日圆通山的樱花烂漫，初夏教场中路两公里的蓝花楹大道铺就紫色地毯，翠湖与大观楼的荷花在盛夏亭亭绽放，而亚洲最大的鲜切花交易市场斗南花市，则让“10元抱走一怀春天”成为触手可及的现实。"
                "今天的昆明，更是一座传统与现代交相辉映的文旅之城。"
                "全长108公里的滇池绿道已升级为集骑行、露营、观光于一体的复合型文旅廊道；"
                "昆明文旅集团同步推出环草海山水览胜、民族风情、东岸花海湿地休闲、南岸渔耕生态四大主题深度线路。"
                "2026滇池国际咖啡文化嘉年华集结200辆咖啡车环湖营业，搭配音乐节、热气球景观等新潮体验。"
                "野生菌上市时节，整座城市开启“食菌狂欢季”；"
                "石林火把节的火光映照着彝族千年的热情。"
                "从“观鸥、赏花、避暑、食菌”的四季文旅IP，到“喝咖啡、吃菌子、过火把节、追滇风”的夏日邀约；"
                "从“六条黄金旅游线路”的全域布局，到“旅居昆明”品牌下62个旅居特色社区的温暖营造——"
                "昆明正以“湖滨春城、山水花都”的独特魅力，让每一位到访者沉浸式体验“有一种叫云南的生活”。"
                "来昆明吧，在22℃的夏天里，与山水相逢，与烟火相拥。"
            )
            script_lines = self.split_script_by_punctuation(script_text)

        script_lines = [line.strip() for line in script_lines if line and line.strip()]
        if not script_lines:
            print("⚠️  预设脚本为空，无法启动脚本循环")
            return

        control_events: "queue.Queue[str]" = queue.Queue()
        stop_event = threading.Event()
        answer_lock = threading.Lock()
        answer_state = {
            "latest_question_id": 0,
            "latest_question": "",
            "latest_answer_id": 0,
            "latest_answer": None,
            "consumed_answer_id": 0,
            "active_generations": 0,
        }

        def generate_answer_worker(question_id: int, question: str):
            with answer_lock:
                answer_state["active_generations"] += 1

            ok_llm, answer = self.ask_bailian_llm(question)
            if not ok_llm:
                answer = f"这个问题我暂时没有回答成功，原因是：{answer}"

            with answer_lock:
                answer_state["active_generations"] -= 1
                if question_id == answer_state["latest_question_id"]:
                    answer_state["latest_answer_id"] = question_id
                    answer_state["latest_answer"] = answer
                    answer_state["latest_question"] = question
                    print(f"🤖 最新问题答案已生成，等待当前小段结束后播报: {answer}")
                else:
                    print(f"↩️  已生成较早问题的答案，但有更新问题，丢弃第 {question_id} 个答案")

        def input_worker():
            print("\n后台输入已开启：输入问题会立即生成答案，并在当前小段播完后插播；输入 /stop 静默；输入 /quit 退出。")
            while not stop_event.is_set():
                try:
                    text = input("后台输入> ").strip()
                except (KeyboardInterrupt, EOFError):
                    control_events.put("/quit")
                    break
                if text:
                    lower_text = text.lower()
                    if lower_text in ("/quit", "quit", "q", "exit", "/stop", "stop"):
                        control_events.put(lower_text)
                        if lower_text in ("/quit", "quit", "q", "exit"):
                            break
                        continue

                    with answer_lock:
                        answer_state["latest_question_id"] += 1
                        question_id = answer_state["latest_question_id"]
                        answer_state["latest_question"] = text
                        answer_state["latest_answer_id"] = 0
                        answer_state["latest_answer"] = None

                    print(f"🙋 收到问题，立即调用大模型生成答案，第 {question_id} 个问题: {text}")
                    threading.Thread(
                        target=generate_answer_worker,
                        args=(question_id, text),
                        name=f"ivh-llm-answer-{question_id}",
                        daemon=True
                    ).start()

        input_thread = threading.Thread(target=input_worker, name="ivh-script-input", daemon=True)
        input_thread.start()

        index = 0
        next_script_time = 0.0
        pause_script_until = 0.0
        last_script_sent_at = 0.0
        waiting_for_agent_reply = False
        agent_sent_at = 0.0
        announced_waiting_answer_id = 0

        print("\n✅ 预设脚本循环已启动")
        print(f"   脚本条数: {len(script_lines)}")
        print(f"   段间人工停顿: {script_interval}s")
        print(f"   大模型: {self.llm_model}")

        try:
            while not stop_event.is_set():
                now = time.time()

                while True:
                    try:
                        control_text = control_events.get_nowait()
                    except queue.Empty:
                        break
                    lower_text = control_text.lower()
                    if lower_text in ("/quit", "quit", "q", "exit"):
                        print("👋 收到退出指令，结束脚本循环")
                        stop_event.set()
                        break
                    if lower_text in ("/stop", "stop"):
                        ok, msg = self.interrupt_current_text()
                        print(f"🛑 已请求打断当前播报: {msg}" if ok else f"⚠️  打断失败: {msg}")
                        pause_script_until = time.time() + agent_cooldown_seconds
                        waiting_for_agent_reply = False
                        last_script_sent_at = 0.0
                        next_script_time = pause_script_until
                if stop_event.is_set():
                    break

                if waiting_for_agent_reply:
                    agent_wait_timeout = agent_sent_at > 0 and now - agent_sent_at >= agent_max_wait_seconds
                    if self._text_over_event.is_set() or agent_wait_timeout:
                        waiting_for_agent_reply = False
                        pause_script_until = time.time() + agent_cooldown_seconds
                        next_script_time = pause_script_until
                        if agent_wait_timeout:
                            print("⚠️  等待智能体播报结束超时，按兜底时间继续故事")
                    else:
                        time.sleep(0.2)
                        continue

                waited_too_long = (
                    last_script_sent_at > 0
                    and now - last_script_sent_at >= script_max_wait_seconds
                )
                ready_for_next_script = (
                    self._text_over_event.is_set()
                    or last_script_sent_at <= 0
                    or waited_too_long
                )

                answer_to_speak = None
                answer_id_to_speak = 0
                latest_question_id = 0
                with answer_lock:
                    latest_question_id = answer_state["latest_question_id"]
                    consumed_answer_id = answer_state["consumed_answer_id"]
                    if latest_question_id > consumed_answer_id:
                        if (
                            answer_state["latest_answer_id"] == latest_question_id
                            and answer_state["latest_answer"]
                        ):
                            answer_id_to_speak = latest_question_id
                            answer_to_speak = answer_state["latest_answer"]

                if ready_for_next_script and answer_to_speak:
                    print(f"🎙️  当前小段已结束，开始播报最新问题答案: {answer_to_speak}")
                    ok, msg = self.send_text_drive(
                        answer_to_speak,
                        chat_round_id=None,
                        chat_command="NotUseChat",
                        interrupt=False
                    )
                    if ok:
                        with answer_lock:
                            if answer_id_to_speak > answer_state["consumed_answer_id"]:
                                answer_state["consumed_answer_id"] = answer_id_to_speak
                        waiting_for_agent_reply = True
                        agent_sent_at = time.time()
                        pause_script_until = float("inf")
                        next_script_time = float("inf")
                        last_script_sent_at = 0.0
                    else:
                        print(f"⚠️  回答播报失败: {msg}")
                        waiting_for_agent_reply = False
                        pause_script_until = time.time() + agent_cooldown_seconds
                        next_script_time = pause_script_until
                    continue

                if ready_for_next_script and latest_question_id > 0 and latest_question_id != announced_waiting_answer_id:
                    with answer_lock:
                        consumed_answer_id = answer_state["consumed_answer_id"]
                        latest_answer_id = answer_state["latest_answer_id"]
                    if latest_question_id > consumed_answer_id and latest_answer_id != latest_question_id:
                        print("⏳ 最新问题答案还在生成，本轮继续读下一小段")
                        announced_waiting_answer_id = latest_question_id

                if now >= pause_script_until and now >= next_script_time and ready_for_next_script:
                    line = script_lines[index % len(script_lines)]
                    ok, msg = self.send_text_drive(
                        line,
                        chat_round_id=None,
                        chat_command="NotUseChat",
                        interrupt=False
                    )
                    if ok:
                        print(f"📜 预设脚本: {line}")
                    else:
                        print(f"⚠️  预设脚本发送失败: {msg}")
                    index += 1
                    last_script_sent_at = time.time() if ok else 0.0
                    next_script_time = time.time() + script_interval

                time.sleep(0.2)

        except KeyboardInterrupt:
            print("\n⚠️  检测到中断，结束脚本循环")
        finally:
            stop_event.set()
            print("🛑 预设脚本循环已停止")
    
    def wait_for_session_ready(self, max_wait_seconds: int = 120) -> Tuple[bool, str]:
        """
        等待会话就绪
        
        Args:
            max_wait_seconds: 最大等待时间（秒）
            
        Returns:
            (是否成功, 错误信息)
        """
        print(f"⏳ 等待会话就绪（最多{max_wait_seconds}秒）...")
        
        start_time = time.time()
        check_interval = 5  # 每5秒检查一次
        
        while time.time() - start_time < max_wait_seconds:
            success, message, status_data = self.query_session_status()
            
            if not success:
                return False, f"查询会话状态失败: {message}"
            
            session_status = status_data.get("SessionStatus")
            is_session_started = status_data.get("IsSessionStarted", False)
            
            if session_status == 1:  # 已就绪
                if is_session_started:
                    print("✅ 会话已就绪且已开启！")
                    return True, "会话已就绪"
                else:
                    # 需要开启会话
                    success, message = self.start_session()
                    if success:
                        print("✅ 会话开启成功！")
                        return True, "会话已就绪"
                    else:
                        return False, f"开启会话失败: {message}"
            elif session_status == 3:  # 准备中
                print(f"⏳ 会话准备中... ({int(time.time() - start_time)}秒)")
            elif session_status == 2:  # 已关闭
                return False, "会话已关闭"
            elif session_status == 4:  # 创建失败
                return False, "会话创建失败"
            else:
                return False, f"未知的会话状态: {session_status}"
            
            time.sleep(check_interval)
        
        return False, f"等待会话就绪超时（{max_wait_seconds}秒）"
    
    # =========================================================
    # TRTC 播放地址解析 & H5 播放器
    # =========================================================
    
    @staticmethod
    def parse_trtc_url(trtc_url: str) -> Optional[Dict]:
        """
        解析 trtc:// 格式的播放地址
        
        示例: trtc://402183406?userId=user_xxx&appId=1400695865&userSig=xxx&privateMapKey=xxx&virtualManUserId=xxx
        
        Returns:
            解析后的字典，包含 roomId, userId, appId, userSig, privateMapKey, virtualManUserId
        """
        try:
            # 去掉 trtc:// 前缀
            stripped = trtc_url.replace("trtc://", "", 1)
            q_idx = stripped.index("?")
            room_id = stripped[:q_idx]
            params = parse_qs(stripped[q_idx + 1:])
            
            return {
                "roomId": int(room_id),
                "userId": params.get("userId", [None])[0],
                "appId": int(params.get("appId", [0])[0]),
                "userSig": params.get("userSig", [None])[0],
                "privateMapKey": params.get("privateMapKey", [""])[0],
                "virtualManUserId": params.get("virtualManUserId", [""])[0],
            }
        except Exception as e:
            print(f"❌ 解析 trtc:// 地址失败: {e}")
            return None
    
    def _ensure_h5_server(self, h5_port: int = 8888):
        """
        确保本地 HTTP 服务器已启动（幂等，不会重复启动）
        
        Args:
            h5_port: HTTP 服务器端口
        """
        if hasattr(self, '_h5_server_started') and self._h5_server_started:
            return
        
        script_dir = os.path.dirname(os.path.abspath(__file__))
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=script_dir)
        
        def run_server():
            try:
                server = http.server.HTTPServer(("0.0.0.0", h5_port), handler)
                print(f"🌐 HTTP 服务器已启动: http://localhost:{h5_port}")
                server.serve_forever()
            except OSError as e:
                if "Address already in use" in str(e):
                    print(f"ℹ️  端口 {h5_port} 已被占用，HTTP 服务器可能已在运行")
                else:
                    print(f"❌ 启动 HTTP 服务器失败: {e}")
        
        server_thread = threading.Thread(target=run_server, daemon=True)
        server_thread.start()
        time.sleep(0.5)
        self._h5_server_started = True
    
    def start_h5_player(self, h5_port: int = 8888) -> Optional[str]:
        """
        根据播放地址协议（trtc:// 或 webrtc://），启动对应的 H5 播放页面
        
        Args:
            h5_port: HTTP 服务器端口
            
        Returns:
            H5 播放页面 URL（如果启动成功）
        """
        if not self.play_stream_addr:
            print("⚠️  播放地址为空，无法启动 H5 播放器")
            return None
        
        script_dir = os.path.dirname(os.path.abspath(__file__))
        
        # ---- TRTC 协议 ----
        if self.play_stream_addr.startswith("trtc://"):
            parsed = self.parse_trtc_url(self.play_stream_addr)
            if not parsed:
                return None
            
            print(f"\n📺 TRTC 播放参数:")
            print(f"   AppId: {parsed['appId']}")
            print(f"   房间号: {parsed['roomId']}")
            print(f"   数智人 UserId: {parsed['virtualManUserId'] or parsed['userId']}")
            
            h5_file = os.path.join(script_dir, "trtc_player.html")
            if not os.path.exists(h5_file):
                print(f"❌ H5 播放页面文件不存在: {h5_file}")
                return None
            
            h5_params = {
                "appId": parsed["appId"],
                "roomId": parsed["roomId"],
                "userId": parsed["userId"],
                "userSig": parsed["userSig"],
                "virtualManUserId": parsed["virtualManUserId"] or parsed["userId"],
            }
            
            self._ensure_h5_server(h5_port)
            query_string = urlencode(h5_params)
            h5_url = f"http://localhost:{h5_port}/trtc_player.html?{query_string}"
        
        # ---- WebRTC 协议 ----
        elif self.play_stream_addr.startswith("webrtc://"):
            h5_file = os.path.join(script_dir, "webrtc_player.html")
            if not os.path.exists(h5_file):
                print(f"❌ H5 播放页面文件不存在: {h5_file}")
                return None
            
            # 检查 TcPlayer SDK 是否存在
            sdk_file = os.path.join(script_dir, "TcPlayer-2.4.5.js")
            if not os.path.exists(sdk_file):
                print(f"❌ TCPlayerLite SDK 文件不存在: {sdk_file}")
                print(f"   请将 TcPlayer-2.4.5.js 放到脚本同目录下")
                return None
            
            print(f"\n📺 WebRTC 播放地址:")
            print(f"   {self.play_stream_addr}")
            
            self._ensure_h5_server(h5_port)
            query_string = urlencode({"url": self.play_stream_addr})
            h5_url = f"http://localhost:{h5_port}/webrtc_player.html?{query_string}"
        
        # ---- RTMP 协议（不需要 H5 播放器） ----
        elif self.play_stream_addr.startswith("rtmp://"):
            print(f"ℹ️  RTMP 播放地址，请使用支持 RTMP 的播放器（如 VLC）打开:")
            print(f"   {self.play_stream_addr}")
            return None
        
        else:
            print(f"⚠️  无法识别的播放地址协议: {self.play_stream_addr}")
            return None
        
        print(f"\n🎬 H5 播放页面地址:")
        print(f"   {h5_url}")
        
        # 自动打开浏览器
        try:
            webbrowser.open(h5_url)
            print("🌐 已自动在浏览器中打开播放页面")
        except Exception:
            print("⚠️  无法自动打开浏览器，请手动复制上方地址到浏览器访问")
        
        return h5_url
    
    def close_session(self,ses='abc') -> Tuple[bool, str]:
        """
        关闭会话
        
        Returns:
            (是否成功, 错误信息)
        """
        # 关闭前先停掉心跳线程，避免它在会话已关的情况下继续发包
        self.stop_heartbeat()

        if ses=='abc':
            return False, "会话ID为空"
        elif ses=='def' and self.session_id:
            pass
        else: self.session_id=ses
        
        #endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/startsession"
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/closesession"
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                "SessionId": self.session_id
            }
        }
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                
                if result.get("Header", {}).get("Code") == 0:
                    print("✅ 会话关闭成功！")
                    return True, "会话关闭成功"
                else:
                    error_msg = result.get("Header", {}).get("Message", "未知错误")
                    return False, f"API返回错误: {error_msg}"
            else:
                return False, f"HTTP请求失败: {response.status_code}"
                
        except Exception as e:
            return False, f"关闭会话时发生异常: {str(e)}"
    
    def checksessionlist(self):
        """
        查询会话列表（调试用）
        """
        #endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/listsessionofassetvk"
        endpoint = "/v2/ivh/sessionmanager/sessionmanagerservice/listsessionofuin"
        req_id = str(uuid.uuid4()).replace('-', '')
        
        # 构建请求体
        payload = {
            "Header": {},
            "Payload": {
                "ReqId": req_id,
                #"AssetVirtualmanKey": self.asset_virtualman_key
            }
        }
        
        # 生成请求URL
        url = self._generate_request_url(endpoint, {"ReqId": req_id})
        
        try:
            headers = {"Content-Type": "application/json;charset=utf-8"}
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                print(f"📋 会话列表: {json.dumps(result, ensure_ascii=False)}")
                return result["Payload"]["Sessions"]
            else:
                print(f"❌ HTTP请求失败: {response.status_code}")
                
        except Exception as e:
            print(f"❌ 查询会话列表时发生异常: {str(e)}")

            
    def run_audio_drive_demo(self, audio_file_path: str):
        """
        运行音频驱动演示
        
        Args:
            audio_file_path: 音频文件路径
        """
        print("=" * 60)
        print("腾讯云智能数智人音频驱动演示")
        print("=" * 60)
        
        # 步骤1: 创建会话（自动选择建流方式）
        print("\n1️⃣ 创建会话...")
        success, message = self.create_session()
        if not success:
            print(f"❌ 创建会话失败: {message}")
            return
        
        # 步骤2: 等待会话就绪
        print("\n2️⃣ 等待会话就绪...")
        success, message = self.wait_for_session_ready()
        if not success:
            print(f"❌ 等待会话就绪失败: {message}")
            return
        
        # 步骤3: 开启会话
        print("\n3️⃣ 开启会话...")
        success, message = self.start_session()
        if not success:
            print(f"❌ 开启会话失败: {message}")
            return
        
        # 步骤3.5: 如果是 TRTC 或 WebRTC 协议，自动启动 H5 播放器
        if self.protocol in ("trtc", "webrtc") and self.play_stream_addr:
            print(f"\n🎬 检测到 {self.protocol.upper()} 协议，启动 H5 播放器...")
            h5_url = self.start_h5_player()
            if h5_url:
                print(f"\n{'='*60}")
                print(f"📺 请在浏览器中查看数智人视频画面")
                print(f"   地址: {h5_url}")
                print(f"{'='*60}")
        
        # 步骤4: 创建WebSocket连接
        print("\n4️⃣ 创建WebSocket连接...")
        success, message = self.create_websocket_connection()
        if not success:
            print(f"❌ 创建WebSocket连接失败: {message}")
            return
        
        # 步骤5: 进入交互循环
        print("\n5️⃣ 会话已就绪，进入交互模式...")
        self._interactive_loop(audio_file_path)
        
        # 步骤6: 关闭会话
        print("\n6️⃣ 关闭会话...")
        self.close_session(ses='def')
        
        print("\n" + "=" * 60)
        print("演示完成！")
        print("=" * 60)

    def _interactive_loop(self, default_audio_path: str = ""):
        """
        命令行交互循环，支持文本驱动和音频驱动
        
        Args:
            default_audio_path: 默认音频文件路径
        """
        print("\n" + "-" * 60)
        print("📋 驱动方式选择：")
        print("  1 - 文本驱动（输入文字让数智人说话）")
        print("  2 - 音频驱动（选择音频文件驱动数智人）")
        print("  3 - 预设脚本循环（后台输入会打断并走智能体）")
        print("  q - 退出")
        print("-" * 60)
        
        while True:
            try:
                choice = input("\n请选择驱动方式 [1/2/3/q]: ").strip().lower()
                
                if choice == 'q' or choice == 'quit' or choice == 'exit':
                    print("👋 退出交互模式")
                    break
                
                elif choice == '1':
                    # 文本驱动子循环，持续输入直到空行退出
                    print("📝 进入文本驱动模式（输入空行返回主菜单）")
                    while True:
                        text = input("请输入文本: ").strip()
                        if not text:
                            print("↩️  返回主菜单")
                            break
                        success, message = self.send_text_drive(text)
                        if not success:
                            print(f"❌ 文本驱动失败: {message}")
                
                elif choice == '2':
                    # 音频驱动
                    if default_audio_path:
                        prompt = f"请输入音频文件路径（直接回车使用默认: {default_audio_path}）: "
                    else:
                        prompt = "请输入音频文件路径: "
                    
                    audio_path = input(prompt).strip()
                    if not audio_path:
                        if default_audio_path:
                            audio_path = default_audio_path
                        else:
                            print("⚠️  未输入音频文件路径，已取消")
                            continue
                    
                    if not os.path.exists(audio_path):
                        print(f"❌ 音频文件不存在: {audio_path}")
                        continue
                    
                    # 转换音频文件
                    print("🔄 正在转换音频文件...")
                    pcm_data = self.convert_audio_to_pcm(audio_path)
                    if not pcm_data:
                        print("❌ 音频转换失败")
                        continue
                    
                    # 发送音频驱动
                    success, message = self.send_audio_drive(pcm_data)
                    if not success:
                        print(f"❌ 音频驱动失败: {message}")
                    else:
                        # 等待音频播放完成
                        audio_duration = len(pcm_data) / 32000
                        wait_time = min(audio_duration + 5, 30)
                        print(f"⏳ 等待音频播放完成（约 {wait_time:.1f} 秒）...")
                        time.sleep(wait_time)

                elif choice == '3':
                    self.run_scripted_interrupt_loop()
                    break
                
                else:
                    print("⚠️  无效的选择，请输入 1、2、3 或 q")
                    print("  1 - 文本驱动")
                    print("  2 - 音频驱动")
                    print("  3 - 预设脚本循环")
                    print("  q - 退出")
            
            except KeyboardInterrupt:
                print("\n\n⚠️  检测到中断，退出交互模式")
                break
            except EOFError:
                print("\n⚠️  输入流结束，退出交互模式")
                break


def main():
    """主函数"""
    # 配置参数（替换为你的实际参数）
    CONFIG = {
        "appkey": os.getenv("TENCENT_IVH_APPKEY", ""),  # 腾讯数智人 appkey
        "accesstoken": os.getenv("TENCENT_IVH_ACCESSTOKEN", ""),  # 腾讯数智人 accesstoken
        "asset_virtualman_key": os.getenv("TENCENT_IVH_ASSET_VIRTUALMAN_KEY", ""),  # 形象资产ID（优先使用）
        "virtualman_project_id": os.getenv("TENCENT_IVH_PROJECT_ID", ""),  # 数智人项目ID
        "protocol": os.getenv("TENCENT_IVH_PROTOCOL", "rtmp"),  # 流协议: "rtmp" / "trtc" / "webrtc"
        # ProtocolOption 配置（可选，按需填写）
        # 场景一：rtmp/webrtc 默认 —— 留空即可
        # 场景二：rtmp/webrtc + 自定义推流地址
        #   "protocol_option": {
        #       "CssCustomPushUrl": "rtmp://domain/appName/streamName?txSecret={0}&txTime={1}"
        #   },
        # 场景三：trtc 调试模式（使用平台统一AppId）
        #   "protocol_option": {
        #       "TrtcUseExternalApp": False
        #   },
        # 场景四：trtc 生产模式（使用外部AppId）
        #   "protocol_option": {
        #       "TrtcUseExternalApp": True,
        #       "TrtcAppId": "20025537",
        #       "TrtcRoomId": 123,           # 或 "TrtcStrRoomId": "room_abc"
        #       "TrtcUserSig": "123",   # 生产模式下必填，平台生成的 UserSig，或使用 SDK 生成的 UserSig
        #       "TrtcUserId": "xxx",       # ⭐ 生成 TrtcUserSig 时使用的 userId，建流时必须复用
        #       "TrtcPrivateMapKey": "dummy"    # 未开启高级权限填 "dummy"
        #   },
        "protocol_option": None,  # 默认不配置

        # ===== 心跳保活（避免 10 分钟无驱动指令被云端断开） =====
        # 文档: https://cloud.tencent.com/document/product/1240/100400
        "enable_heartbeat": False,       # 启动开关，关掉设为 False
        "heartbeat_interval": 45.0,     # 秒；腾讯云要求 30 < interval < 60

        # ===== 百炼大模型问答配置 =====
        "llm_api_key": os.getenv("BAILIAN_API_KEY", ""),
        "llm_model": os.getenv("BAILIAN_MODEL", "qwen-plus"),
        "llm_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    }
    
    # 检查配置文件
    if not CONFIG["appkey"] or not CONFIG["accesstoken"]:
        print("❌ 请先配置环境变量：")
        print("   TENCENT_IVH_APPKEY")
        print("   TENCENT_IVH_ACCESSTOKEN")
        print("   TENCENT_IVH_ASSET_VIRTUALMAN_KEY 或 TENCENT_IVH_PROJECT_ID")
        print("   BAILIAN_API_KEY（模式 3 需要）")
        return
    
    # 检查建流参数
    asset_key = CONFIG["asset_virtualman_key"]
    project_id = CONFIG.get("virtualman_project_id", "")
    
    # 如果 asset_virtualman_key 还是占位符，视为空
    if asset_key == "":
        asset_key = ""
    
    if not asset_key and not project_id:
        print("❌ 请至少提供 AssetVirtualmanKey 或 VirtualmanProjectId 中的一个")
        return
    
    # 创建数智人实例
    virtual_human = TencentVirtualHuman(
        appkey=CONFIG["appkey"],
        accesstoken=CONFIG["accesstoken"],
        asset_virtualman_key=asset_key,
        virtualman_project_id=project_id,
        protocol=CONFIG.get("protocol", "webrtc"),
        protocol_option=CONFIG.get("protocol_option"),
        enable_heartbeat=CONFIG.get("enable_heartbeat", True),
        heartbeat_interval=CONFIG.get("heartbeat_interval", 45.0),
        llm_api_key=CONFIG.get("llm_api_key", ""),
        llm_model=CONFIG.get("llm_model", "qwen-plus"),
        llm_base_url=CONFIG.get("llm_base_url", "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"),
    )

    templits = virtual_human.checksessionlist()  # 可选：查询会话列表，调试用
    print(f"历史会话列表: {json.dumps(templits, ensure_ascii=False)}")
    for item in templits:
        virtual_human.close_session(item['SessionId'])
    



    try:
        # 运行演示（无默认音频路径，用户在交互模式中输入）
        virtual_human.run_audio_drive_demo("")
    except KeyboardInterrupt:
        print("\n\n⚠️  用户中断，正在清理...")
        virtual_human.close_session()
    except Exception as e:
        print(f"\n❌ 发生未预期的错误: {str(e)}")
        virtual_human.close_session()


if __name__ == "__main__":
    main()
