using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;

namespace System.Configuration.Internal
{
    /// <summary>
    /// 战斗端纯本地「对局发言屏蔽」引擎（零额外 Hook、零常驻线程、500ms 热更新）。
    ///
    /// 协同 StreamerMode 的 ChatJobSystem.ParseChatXml(string, out ChatHistroyData) 钩子：
    ///   - 对已解析的 ChatHistroyData 检查 SenderName；
    ///   - 命中 %LOCALAPPDATA%\ssjj-toolbox\chat_mute.json 中的屏蔽名单时，
    ///     清空 out 参数并让 ParseChatXml 直接返回 false，战斗聊天栏完全不加载该发言；
    ///   - 不拦截系统/连杀通报（SenderName 为空），不修改任何上行/下行网络包；
    ///   - 同时节流导出当前对局内已见玩家与发言者到 battle_chat_players.json，供工具箱一键点选屏蔽。
    /// </summary>
    internal static class ChatMute
    {
        private const int ConfigCheckIntervalMs = 500;
        private const int PlayersFlushIntervalMs = 2000;
        private const int MaxObservedPlayers = 64;

        private static readonly BindingFlags All =
            BindingFlags.Public | BindingFlags.NonPublic |
            BindingFlags.Static | BindingFlags.Instance |
            BindingFlags.FlattenHierarchy;

        private static readonly string ToolboxDir = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "ssjj-toolbox");

        private static readonly string ConfigPath = Path.Combine(ToolboxDir, "chat_mute.json");
        private static readonly string PlayersPath = Path.Combine(ToolboxDir, "battle_chat_players.json");

        // 配置热加载状态
        private static readonly object _cfgLock = new object();
        internal static Func<string, string> DisplayNameResolver;
        private static int _lastCheckTick;
        private static DateTime _lastMtime = DateTime.MinValue;
        private static bool _fileExisted;
        private static volatile bool _enabled;
        private static volatile string[] _mutedPlayers = new string[0];
        private static volatile bool _restored;
        private static int _blockedCount;

        // ChatHistroyData.SenderName 反射缓存
        private static readonly object _memberLock = new object();
        private static Type _cachedChatDataType;
        private static FieldInfo _fSenderName;
        private static PropertyInfo _pSenderName;

        // OneKillInfoData.PlayerName 反射缓存（仅用于记录对局内玩家名单）
        private static Type _cachedRowType;
        private static PropertyInfo _pRowPlayerName;

        // 当前对局玩家/发言者记录（按去除区服前缀后的裸昵称去重，优先保留带 [区服] 前缀的完整名）
        private static readonly object _playersLock = new object();
        private static readonly List<string> _observedOrder = new List<string>();
        private static readonly Dictionary<string, int> _observedIndexByBare =
            new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
        private static bool _playersDirty;
        private static int _lastFlushTick;

        /// <summary>
        /// 供 StreamerMode 的 ParseChatXml Hook 在原方法返回 true 后调用。
        /// 返回 true 表示应直接丢弃该条发言（不加载到聊天栏）。
        /// </summary>
        public static bool ShouldBlockParsedChat(object chatData, string rawXml)
        {
            if (_restored || chatData == null) return false;
            try
            {
                string sender = ReadSenderName(chatData);
                if (string.IsNullOrEmpty(sender)) return false;

                RecordObservedPlayer(sender);
                FlushObservedPlayersIfDue();

                RefreshConfigIfDue();
                if (!_enabled) return false;

                string[] muted = _mutedPlayers;
                if (muted == null || muted.Length == 0) return false;

                if (!IsNameMuted(sender, muted)) return false;

                _blockedCount++;
                if (_blockedCount <= 5 || (_blockedCount % 10) == 0)
                {
                    Loader.Log("[chatmute] 已拦截屏蔽玩家发言（本局累计 " + _blockedCount + " 条）");
                }
                return true;
            }
            catch
            {
                return false;
            }
        }

        /// <summary>
        /// 轻量记录当前对局计分板里的玩家名字，便于在工具箱里直接点选屏蔽（不修改任何游戏数据）。
        /// </summary>
        public static void ObserveAllKillData(object data, PropertyInfo pAllKillList)
        {
            if (_restored || data == null || pAllKillList == null) return;
            try
            {
                IList list = pAllKillList.GetValue(data, null) as IList;
                if (list == null || list.Count == 0) return;

                for (int i = 0; i < list.Count; i++)
                {
                    object item = list[i];
                    if (item == null) continue;
                    Type itemType = item.GetType();
                    if (_cachedRowType != itemType)
                    {
                        _cachedRowType = itemType;
                        _pRowPlayerName = itemType.GetProperty("PlayerName", All);
                    }
                    if (_pRowPlayerName == null) continue;
                    string name = _pRowPlayerName.GetValue(item, null) as string;
                    if (!string.IsNullOrEmpty(name))
                        RecordObservedPlayer(name);
                }
                FlushObservedPlayersIfDue();
            }
            catch { }
        }

        public static int Restore()
        {
            _restored = true;
            DisplayNameResolver = null;
            lock (_playersLock)
            {
                _observedOrder.Clear();
                _observedIndexByBare.Clear();
                _playersDirty = false;
            }
            try
            {
                if (File.Exists(PlayersPath))
                    File.Delete(PlayersPath);
            }
            catch { }
            return 0;
        }

        // ------------------------------------------------------------------ 名称匹配逻辑
        internal static bool IsNameMuted(string senderName, string[] mutedList)
        {
            if (string.IsNullOrEmpty(senderName) || mutedList == null || mutedList.Length == 0)
                return false;

            string sender = senderName.Trim();
            if (sender.Length == 0) return false;
            string bareSender = StripLeadingServerTag(sender);
            bool senderHasTag = !string.Equals(bareSender, sender, StringComparison.Ordinal);

            for (int i = 0; i < mutedList.Length; i++)
            {
                string entry = mutedList[i];
                if (string.IsNullOrEmpty(entry)) continue;
                entry = entry.Trim();
                if (entry.Length == 0) continue;

                // 1. 完整名称匹配（忽略大小写）
                if (string.Equals(sender, entry, StringComparison.OrdinalIgnoreCase))
                    return true;

                string bareEntry = StripLeadingServerTag(entry);
                bool entryHasTag = !string.Equals(bareEntry, entry, StringComparison.Ordinal);

                // 2. 屏蔽项未写区服前缀（如「张三」）时，匹配带任意区服前缀的「[电6]张三」
                if (!entryHasTag)
                {
                    if (senderHasTag &&
                        string.Equals(bareSender, entry, StringComparison.OrdinalIgnoreCase))
                        return true;
                }
                else
                {
                    // 3. 屏蔽项带区服前缀（如「[电6]张三」），但聊天 SenderName 不带前缀时也命中
                    if (!senderHasTag &&
                        string.Equals(sender, bareEntry, StringComparison.OrdinalIgnoreCase))
                        return true;
                }
            }
            return false;
        }

        internal static string StripLeadingServerTag(string value)
        {
            if (string.IsNullOrEmpty(value) || value[0] != '[') return value ?? "";
            int end = value.IndexOf(']');
            if (end <= 1 || end > 6) return value;
            string inside = value.Substring(1, end - 1);
            return IsServerTag(inside) ? value.Substring(end + 1).Trim() : value;
        }

        private static bool IsServerTag(string value)
        {
            string server = (value ?? "").Trim();
            if (server.Length < 2) return false;
            if (server.StartsWith("联通", StringComparison.Ordinal) ||
                server.StartsWith("电信", StringComparison.Ordinal) ||
                server.StartsWith("双线", StringComparison.Ordinal))
            {
                server = server.Substring(2);
            }
            else if ("联电双".IndexOf(server[0]) >= 0)
            {
                server = server.Substring(1);
            }
            else
            {
                return false;
            }
            if (server.EndsWith("区", StringComparison.Ordinal))
                server = server.Substring(0, server.Length - 1);
            if (server.Length == 1 && "一二三四五六七八九".IndexOf(server[0]) >= 0)
                return true;
            int number;
            return int.TryParse(server, NumberStyles.Integer, CultureInfo.InvariantCulture, out number) &&
                   number >= 1 && number <= 9;
        }

        // ------------------------------------------------------------------ 反射读取 SenderName
        private static string ReadSenderName(object chatData)
        {
            Type t = chatData.GetType();
            if (_cachedChatDataType != t)
            {
                lock (_memberLock)
                {
                    if (_cachedChatDataType != t)
                    {
                        _fSenderName = t.GetField("SenderName", All);
                        _pSenderName = _fSenderName == null ? t.GetProperty("SenderName", All) : null;
                        _cachedChatDataType = t;
                    }
                }
            }
            if (_fSenderName != null)
                return (_fSenderName.GetValue(chatData) as string) ?? "";
            if (_pSenderName != null)
                return (_pSenderName.GetValue(chatData, null) as string) ?? "";
            return "";
        }

        // ------------------------------------------------------------------ 配置热加载
        internal static void RefreshConfigIfDue()
        {
            int now = Environment.TickCount;
            int elapsed = unchecked(now - _lastCheckTick);
            if (elapsed >= 0 && elapsed < ConfigCheckIntervalMs) return;

            lock (_cfgLock)
            {
                now = Environment.TickCount;
                elapsed = unchecked(now - _lastCheckTick);
                if (elapsed >= 0 && elapsed < ConfigCheckIntervalMs) return;
                _lastCheckTick = now;
                ReloadConfigCore(ConfigPath);
            }
        }

        internal static void ReloadConfigFromPath(string path)
        {
            lock (_cfgLock)
            {
                _lastCheckTick = Environment.TickCount;
                _lastMtime = DateTime.MinValue;
                _fileExisted = false;
                ReloadConfigCore(path);
            }
        }

        private static void ReloadConfigCore(string path)
        {
            try
            {
                if (string.IsNullOrEmpty(path) || !File.Exists(path))
                {
                    if (_fileExisted || _enabled || _mutedPlayers.Length > 0)
                    {
                        _fileExisted = false;
                        _lastMtime = DateTime.MinValue;
                        _enabled = false;
                        _mutedPlayers = new string[0];
                    }
                    return;
                }

                DateTime mtime = File.GetLastWriteTimeUtc(path);
                if (_fileExisted && mtime == _lastMtime) return;

                string json = File.ReadAllText(path, Encoding.UTF8);
                bool enabled = ExtractJsonBool(json, "enabled", false);
                string[] players = ExtractJsonStringArray(json, "muted_players");

                _fileExisted = true;
                _lastMtime = mtime;
                _enabled = enabled;
                _mutedPlayers = players;
            }
            catch { }
        }

        // ------------------------------------------------------------------ 观察到的对局玩家导出
        private static string ResolveObservedName(string name)
        {
            if (string.IsNullOrEmpty(name)) return "";
            Func<string, string> resolver = DisplayNameResolver;
            if (resolver == null) return name;
            try
            {
                string mapped = resolver(name);
                return string.IsNullOrEmpty(mapped) ? name : mapped.Trim();
            }
            catch
            {
                return name;
            }
        }

        private static void RecordObservedPlayer(string name)
        {
            if (string.IsNullOrEmpty(name)) return;
            string raw = name.Trim();
            if (raw.Length == 0 || raw.Length > 64) return;
            if (string.Equals(raw, "我", StringComparison.Ordinal)) return;

            string clean = ResolveObservedName(raw);
            if (clean.Length == 0 || clean.Length > 64) return;
            if (string.Equals(clean, "我", StringComparison.Ordinal)) return;
            bool wasMapped = !string.Equals(clean, raw, StringComparison.Ordinal);

            string bare = StripLeadingServerTag(clean);
            if (string.IsNullOrEmpty(bare)) return;
            bool hasTag = !string.Equals(bare, clean, StringComparison.Ordinal);

            lock (_playersLock)
            {
                if (wasMapped)
                {
                    string rawBare = StripLeadingServerTag(raw);
                    if (!string.IsNullOrEmpty(rawBare) &&
                        !string.Equals(rawBare, bare, StringComparison.OrdinalIgnoreCase))
                    {
                        RemoveObservedByBareLocked(rawBare);
                    }
                }
                int existingIdx;
                if (_observedIndexByBare.TryGetValue(bare, out existingIdx))
                {
                    if (hasTag && existingIdx >= 0 && existingIdx < _observedOrder.Count)
                    {
                        string existing = _observedOrder[existingIdx];
                        string existingBare = StripLeadingServerTag(existing);
                        bool existingHasTag = !string.Equals(existingBare, existing, StringComparison.Ordinal);
                        if (!existingHasTag)
                        {
                            _observedOrder[existingIdx] = clean;
                            _playersDirty = true;
                        }
                    }
                    return;
                }
                if (_observedOrder.Count >= MaxObservedPlayers) return;
                _observedIndexByBare[bare] = _observedOrder.Count;
                _observedOrder.Add(clean);
                _playersDirty = true;
            }
        }

        private static void RemoveObservedByBareLocked(string bare)
        {
            int idx;
            if (!_observedIndexByBare.TryGetValue(bare, out idx)) return;
            if (idx >= 0 && idx < _observedOrder.Count)
                _observedOrder.RemoveAt(idx);
            _observedIndexByBare.Clear();
            for (int i = 0; i < _observedOrder.Count; i++)
            {
                string b = StripLeadingServerTag(_observedOrder[i]);
                if (!string.IsNullOrEmpty(b) && !_observedIndexByBare.ContainsKey(b))
                    _observedIndexByBare[b] = i;
            }
            _playersDirty = true;
        }

        private static void FlushObservedPlayersIfDue()
        {
            if (!_playersDirty || _restored) return;
            int now = Environment.TickCount;
            int elapsed = unchecked(now - _lastFlushTick);
            if (_lastFlushTick != 0 && elapsed >= 0 && elapsed < PlayersFlushIntervalMs)
                return;

            string[] snapshot;
            lock (_playersLock)
            {
                if (!_playersDirty) return;
                _playersDirty = false;
                _lastFlushTick = now;

                // 写入前再做一次直播伪装映射与去重，确保中途开启直播模式也不会残留真实昵称/区服
                List<string> dedup = new List<string>(_observedOrder.Count);
                Dictionary<string, int> idxByBare = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
                for (int i = 0; i < _observedOrder.Count; i++)
                {
                    string mapped = ResolveObservedName(_observedOrder[i]);
                    if (string.IsNullOrEmpty(mapped) || string.Equals(mapped, "我", StringComparison.Ordinal))
                        continue;
                    string bare = StripLeadingServerTag(mapped);
                    if (string.IsNullOrEmpty(bare)) continue;
                    bool hasTag = !string.Equals(bare, mapped, StringComparison.Ordinal);
                    int prevIdx;
                    if (idxByBare.TryGetValue(bare, out prevIdx))
                    {
                        if (hasTag && string.Equals(StripLeadingServerTag(dedup[prevIdx]), dedup[prevIdx], StringComparison.Ordinal))
                            dedup[prevIdx] = mapped;
                        continue;
                    }
                    idxByBare[bare] = dedup.Count;
                    dedup.Add(mapped);
                }
                _observedOrder.Clear();
                _observedOrder.AddRange(dedup);
                _observedIndexByBare.Clear();
                foreach (KeyValuePair<string, int> kv in idxByBare)
                    _observedIndexByBare[kv.Key] = kv.Value;
                snapshot = dedup.ToArray();
            }

            try
            {
                Directory.CreateDirectory(ToolboxDir);
                StringBuilder sb = new StringBuilder();
                sb.Append("{\"players\":[");
                for (int i = 0; i < snapshot.Length; i++)
                {
                    if (i > 0) sb.Append(',');
                    sb.Append('"');
                    AppendJsonEscaped(sb, snapshot[i]);
                    sb.Append('"');
                }
                sb.Append("]}");
                File.WriteAllText(PlayersPath, sb.ToString(), new UTF8Encoding(false));
            }
            catch { }
        }

        private static void AppendJsonEscaped(StringBuilder sb, string s)
        {
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\b': sb.Append("\\b"); break;
                    case '\f': sb.Append("\\f"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20)
                            sb.AppendFormat(CultureInfo.InvariantCulture, "\\u{0:x4}", (int)c);
                        else
                            sb.Append(c);
                        break;
                }
            }
        }

        // ------------------------------------------------------------------ 轻量零依赖 JSON 解析
        private static bool ExtractJsonBool(string json, string key, bool defaultValue)
        {
            if (string.IsNullOrEmpty(json)) return defaultValue;
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*(true|false)", RegexOptions.IgnoreCase);
            if (!m.Success) return defaultValue;
            return m.Groups[1].Value.Equals("true", StringComparison.OrdinalIgnoreCase);
        }

        internal static string[] ExtractJsonStringArray(string json, string key)
        {
            if (string.IsNullOrEmpty(json)) return new string[0];
            Match m = Regex.Match(json, "\"" + Regex.Escape(key) + "\"\\s*:\\s*\\[", RegexOptions.Singleline);
            if (!m.Success) return new string[0];

            List<string> items = new List<string>();
            int idx = m.Index + m.Length;
            int len = json.Length;
            while (idx < len)
            {
                char c = json[idx];
                if (c == ']') break;
                if (c == '"')
                {
                    idx++;
                    int start = idx;
                    while (idx < len)
                    {
                        if (json[idx] == '\\')
                        {
                            idx += 2;
                            continue;
                        }
                        if (json[idx] == '"') break;
                        idx++;
                    }
                    if (idx >= len) break;
                    string raw = json.Substring(start, idx - start);
                    string val = UnescapeJsonString(raw).Trim();
                    if (val.Length > 0) items.Add(val);
                }
                idx++;
            }
            return items.ToArray();
        }

        private static string UnescapeJsonString(string s)
        {
            if (string.IsNullOrEmpty(s) || s.IndexOf('\\') < 0) return s ?? "";
            StringBuilder sb = new StringBuilder(s.Length);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if (c != '\\' || i + 1 >= s.Length)
                {
                    sb.Append(c);
                    continue;
                }
                char next = s[++i];
                switch (next)
                {
                    case '"': sb.Append('"'); break;
                    case '\\': sb.Append('\\'); break;
                    case '/': sb.Append('/'); break;
                    case 'b': sb.Append('\b'); break;
                    case 'f': sb.Append('\f'); break;
                    case 'n': sb.Append('\n'); break;
                    case 'r': sb.Append('\r'); break;
                    case 't': sb.Append('\t'); break;
                    case 'u':
                        if (i + 4 < s.Length)
                        {
                            string hex = s.Substring(i + 1, 4);
                            int code;
                            if (int.TryParse(hex, NumberStyles.HexNumber, CultureInfo.InvariantCulture, out code))
                            {
                                sb.Append((char)code);
                                i += 4;
                                break;
                            }
                        }
                        sb.Append("\\u");
                        break;
                    default:
                        sb.Append(next);
                        break;
                }
            }
            return sb.ToString();
        }
    }
}
