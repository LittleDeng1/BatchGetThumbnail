from difflib import SequenceMatcher
import msvcrt
import os
from pathlib import Path
import re
import sys
import time
import traceback
from mutagen import File as MutagenFile
from mutagen.aiff import AIFF
from mutagen.id3 import ID3
from mutagen.wave import WAVE
import requests


def press_any_key_to_exit(code=0):
  """Windows 专用：按任意键退出，防止窗口闪退"""
  print("\n========================================")
  print("按任意键退出程序...")
  try:
    msvcrt.getch()
  except Exception:
    input("（当前终端不支持单键检测，请按回车键退出...）")
  sys.exit(code)


def prompt_yes_no(prompt_text):
  """循环询问 Y/N（不分大小写），返回 True 表示 Y，False 表示 N"""
  while True:
    ans = input(prompt_text).strip().lower()
    if ans in ("y", "yes"):
      return True
    if ans in ("n", "no"):
      return False
    print("  [提示] 输入无效，请输入 Y 或 N（不分大小写）。")


def prompt_threshold_0_99(prompt_text, default=60):
  """循环询问 0-99 的整数阈值；留空则使用默认值（默认 60）"""
  while True:
    raw = input(prompt_text).strip()
    if raw == "":
      print(f"  [提示] 未填写阈值，使用默认值: {default}")
      return default
    if re.fullmatch(r"\d+", raw):
      val = int(raw)
      if 0 <= val <= 99:
        return val
    print(
        "  [提示] 输入无效：可直接回车使用默认 60，或仅填写 0 到 99 之间的整数。"
    )


def parse_from_filename(filename_stem):
  """尝试从文件名解析艺人名和标题名 (支持 '艺人 - 标题' 的常见结构)"""
  parts = re.split(r"\s+[-–—]\s+", filename_stem, maxsplit=1)
  if len(parts) == 2:
    artist, title = parts[0].strip(), parts[1].strip()
    if artist and title:
      return artist, title
  return None, None


def get_first_tag_value(audio, key):
  """安全提取 easy=True 标签字典中的首个非空字符串"""
  if audio is None:
    return None
  vals = audio.get(key)
  if not vals:
    return None
  val = str(vals[0]).strip()
  return val if val else None


def extract_id3_frame_text(id3_obj, frame_ids):
  """从 ID3 对象按优先级提取文本帧内容"""
  if id3_obj is None:
    return None
  for fid in frame_ids:
    frame = id3_obj.get(fid)
    if frame is not None and getattr(frame, "text", None):
      for t in frame.text:
        s = str(t).strip()
        if s:
          return s
  return None


def read_audio_tags(file_path):
  """
  读取音频文件的 artist、title、album 标签。
  针对 WAV 及 AIFF (.aif / .aiff) 内嵌 ID3 的文件，同时检查 easy=True 与底层 ID3 帧，避免漏读。
  """
  artist = None
  title = None
  album = None
  ext = file_path.suffix.lower()

  try:
    audio = MutagenFile(file_path, easy=True)
    if audio is not None:
      artist = get_first_tag_value(audio, "artist")
      title = get_first_tag_value(audio, "title")
      album = get_first_tag_value(audio, "album")
  except Exception as e:
    print(f"    [警告] easy 模式读取标签异常 ({file_path.name}): {e}")

  if not (artist and title and album) or ext in {".wav", ".aif", ".aiff"}:
    id3_tags = None
    try:
      if ext == ".wav":
        wav_obj = WAVE(file_path)
        if isinstance(wav_obj.tags, ID3):
          id3_tags = wav_obj.tags
      elif ext in {".aif", ".aiff"}:
        aiff_obj = AIFF(file_path)
        if isinstance(aiff_obj.tags, ID3):
          id3_tags = aiff_obj.tags
    except Exception:
      pass

    if id3_tags is None:
      try:
        id3_tags = ID3(file_path)
      except Exception:
        id3_tags = None

    if id3_tags is not None:
      if not artist:
        artist = extract_id3_frame_text(id3_tags, ["TPE1", "TPE2", "TOPE"])
      if not title:
        title = extract_id3_frame_text(id3_tags, ["TIT2"])
      if not album:
        album = extract_id3_frame_text(id3_tags, ["TALB", "TOAL"])

  return artist, title, album


def clean_version_tags(text):
  """
  移除指定版本/混音无关字样：
  - "Extended Mix"（含 "(Extended Mix)" / "[Extended Mix]"）会被完整清洗
  - 若为 "Extended Remix"、"Extended * Remix"、"Extended * Mix"，仅清洗 "Extended" 一词
  - 清洗 Extended / Radio / Instrumental / Mix Cut / Mixed 及常见无关词
  - 不清洗 Club Mix / VIP Mix / Remix / Edit
  """
  if not text:
    return text

  cleaned = text

  # 1. 先完整清洗括号包裹的 "Extended Mix"（避免残留 "( Mix)"）
  cleaned = re.sub(
      r"[\(\[\{]\s*extended\s+mix\s*[\)\]\}]",
      " ",
      cleaned,
      flags=re.IGNORECASE,
  )

  # 2. 处理 "Extended * Remix" / "Extended * Mix"（有中间词时只去掉 "Extended"）
  cleaned = re.sub(
      r"\bextended(?=\s+[^\(\)\[\]\{\}\s]+(?:\s+[^\(\)\[\]\{\}\s]+)*\s+(?:remix|mix)\b)",
      "",
      cleaned,
      flags=re.IGNORECASE,
  )

  # 3. 处理括号/方括号内包含目标清洗词的片段（避开 Club Mix / VIP Mix / Remix / Edit）
  paren_patterns = [
      r"[\(\[\{][^)\]\}]*\b(?:extended(?:\s+(?!remix\b)(?:mix|version|cut))?|radio(?:\s+(?:edit|version|cut))?|instrumental(?:\s+(?:mix|version))?|mix\s+cut|mixed|remaster(?:ed)?(?:\s+\d{4})?|acoustic|live|explicit|clean)\b[^)\]\}]*[\)\]\}]",
  ]
  for pat in paren_patterns:
    cleaned = re.sub(pat, " ", cleaned, flags=re.IGNORECASE)

  # 4. 处理裸露的目标词组：完整清洗 "Extended Mix" 等，保留 "Extended Remix" 中的 Remix
  phrase_patterns = [
      r"\bextended\s+mix\b",
      r"\bextended\s+version\b",
      r"\bextended\s+cut\b",
      r"\bextended\b(?=\s+remix\b)",
      r"\bextended\b(?!\s+[^\(\)\[\]\{\}\s]+(?:\s+[^\(\)\[\]\{\}\s]+)*\s+(?:remix|mix)\b)",
      r"\bradio\s+edit\b",
      r"\bradio\s+version\b",
      r"\bradio\s+cut\b",
      r"\bradio\b",
      r"\binstrumental\s+mix\b",
      r"\binstrumental\s+version\b",
      r"\binstrumental\b",
      r"\bmix\s+cut\b",
      r"\bmixed\b",
      r"\bremastered(?:\s+\d{4})?\b",
      r"\bremaster(?:\s+\d{4})?\b",
      r"\bacoustic\b",
      r"\blive(?:\s+at\s+.*)?\b",
      r"\bexplicit\b",
      r"\bclean\b",
  ]
  for pat in phrase_patterns:
    cleaned = re.sub(pat, " ", cleaned, flags=re.IGNORECASE)

  # 清理残留的尾部连字符、多余空白与空括号
  cleaned = re.sub(r"\(\s*\)|\[\s*\]|\{\s*\}", " ", cleaned)
  cleaned = re.sub(r"\s+[-–—]\s*$", "", cleaned)
  cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -–—\t\r\n")
  return cleaned if cleaned else text


def split_multi_artists(artist_str):
  """拆分多艺人字符串，返回 (清洗分隔符后的合并艺人串, 拆分出的艺人列表)"""
  if not artist_str:
    return None, []

  split_pattern = re.compile(
      r"(?:\s+(?:presents|pres\.?|feat\.?|ft\.?|featuring|vs\.?|and)\s+)"
      r"|(?:\s*&\s*)"
      r"|(?:\s+[xX×]\s+)"
      r"|(?:[,/／；、]+)",
      flags=re.IGNORECASE,
  )

  raw_parts = split_pattern.split(artist_str)
  artists = [
      p.strip(" -–—()[]{}")
      for p in raw_parts
      if p and p.strip(" -–—()[]{}")
  ]

  if len(artists) <= 1:
    x_parts = [
        p.strip()
        for p in re.split(r"(?<=\w)[xX×](?=\w)", artist_str)
        if p.strip()
    ]
    if len(x_parts) > 1:
      artists = x_parts

  if not artists:
    return artist_str.strip(), []

  joined_cleaned = " ".join(artists)
  return joined_cleaned, artists


def calc_similarity(a, b):
  """计算两个字符串的相似度 (0.0 ~ 1.0)"""
  if not a or not b:
    return 0.0
  al = a.strip().lower()
  bl = b.strip().lower()
  if not al or not bl:
    return 0.0
  if al == bl:
    return 1.0
  ratio = SequenceMatcher(None, al, bl).ratio()
  if al in bl or bl in al:
    ratio = max(ratio, 0.85)
  return ratio


def score_match_item(
    item, expected_artist=None, expected_title=None, expected_album=None
):
  """对单条搜索结果计算匹配准确度评分 (0-100 整数)"""
  res_artist = str(item.get("artistName", "")).strip()
  res_title = str(item.get("trackName", "")).strip()
  res_album = str(item.get("collectionName", "")).strip()

  weights = []
  scores = []

  if expected_artist:
    weights.append(0.45)
    scores.append(calc_similarity(expected_artist, res_artist))
  if expected_title:
    weights.append(0.40)
    scores.append(calc_similarity(expected_title, res_title))
  if expected_album:
    weights.append(0.15)
    scores.append(calc_similarity(expected_album, res_album))

  if not weights:
    return 50

  total_w = sum(weights)
  weighted_ratio = sum(w * s for w, s in zip(weights, scores)) / total_w
  return max(0, min(100, round(weighted_ratio * 100)))


def normalize_artwork_base_url(artwork_url):
  """将 Apple Music / iTunes 封面 URL 转换为可拼接分辨率的基础 URL"""
  if not artwork_url:
    return None
  s = str(artwork_url).strip()
  s = re.sub(
      r"/\{w\}x\{h\}[^/]*\.(?:jpg|jpeg|png|\{f\})$",
      "",
      s,
      flags=re.IGNORECASE,
  )
  s = re.sub(r"/\d+x\d+[^/]*\.(?:jpg|jpeg|png)$", "", s, flags=re.IGNORECASE)
  return s if s else None


def search_apple_music_candidates(
    query_text,
    session,
    stage_name="",
    expected_artist=None,
    expected_title=None,
    expected_album=None,
):
  """
  从 Apple Music (iTunes Search API) 搜索并返回：
  (best_candidate_dict_or_None, candidates_list)
  """
  url = "https://itunes.apple.com/search"
  params = {
      "term": query_text,
      "media": "music",
      "entity": "song",
      "limit": 10,
  }

  try:
    resp = session.get(url, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    results = data.get("results", [])

    if not results:
      return None, []

    candidates = []
    for item in results:
      base_url = normalize_artwork_base_url(item.get("artworkUrl100"))
      if not base_url:
        continue
      artist_name = str(item.get("artistName", "")).strip() or "未知艺人"
      track_name = str(item.get("trackName", "")).strip() or "未知歌名"
      album_name = str(item.get("collectionName", "")).strip() or "未知专辑"
      score = score_match_item(
          item,
          expected_artist=expected_artist,
          expected_title=expected_title,
          expected_album=expected_album,
      )
      candidates.append({
          "artist": artist_name,
          "title": track_name,
          "album": album_name,
          "base_url": base_url,
          "score": score,
          "stage": stage_name,
      })

    if not candidates:
      return None, []

    best = max(candidates, key=lambda c: c["score"])
    return best, candidates

  except requests.RequestException as e:
    print(f"    [网络错误] 请求 Apple Music API 失败: {e}")
    return None, []
  except Exception as e:
    print(f"    [解析错误] 处理 API 返回数据时出错: {e}")
    return None, []


def search_bendodson_candidates(
    query_text,
    session,
    stage_name="第7阶段 - Ben Dodson",
    expected_artist=None,
    expected_title=None,
    expected_album=None,
):
  """
  调用 Ben Dodson 接口：https://api.bendodson.com/v1/artwork/apple-music/search
  请求载荷：{"query": "关键词", "storefront": "us"}
  若 data.albums 没有返回内容，则视为无搜索结果，不输出详细日志。
  """
  api_url = "https://api.bendodson.com/v1/artwork/apple-music/search"
  payload = {"query": query_text, "storefront": "us"}
  headers = {
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
          " (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
      ),
      "Accept": "application/json, text/plain, */*",
      "Content-Type": "application/json",
      "Origin": "https://bendodson.com",
      "Referer": "https://bendodson.com/",
  }

  try:
    resp = session.post(api_url, json=payload, headers=headers, timeout=20)
    resp.raise_for_status()
    data = resp.json()

    albums = None
    if isinstance(data, dict):
      data_node = data.get("data")
      if isinstance(data_node, dict):
        albums = data_node.get("albums")

    if not isinstance(albums, list) or len(albums) == 0:
      return []

    candidates = []
    for entry in albums:
      if not isinstance(entry, dict):
        continue

      artist_name = str(entry.get("artist") or "").strip() or "未知艺人"
      album_title = str(entry.get("title") or "").strip() or "未知专辑"
      thumb_url = str(entry.get("thumb") or "").strip()
      base_url = normalize_artwork_base_url(thumb_url)
      if not base_url:
        continue

      norm_item = {
          "artistName": artist_name,
          "trackName": expected_title or album_title,
          "collectionName": album_title,
      }
      score = score_match_item(
          norm_item,
          expected_artist=expected_artist,
          expected_title=expected_title,
          expected_album=(expected_album or album_title),
      )
      candidates.append({
          "artist": artist_name,
          "title": expected_title or album_title,
          "album": album_title,
          "base_url": base_url,
          "score": score,
          "stage": stage_name,
      })

    return candidates

  except requests.RequestException as e:
    print(f"    [网络错误] 请求 Ben Dodson 接口失败: {e}")
    return []
  except Exception as e:
    print(f"    [解析错误] 处理 Ben Dodson 响应数据时出错: {e}")
    return []


def download_image(url, save_path, session):
  """下载图片并保存到指定路径（支持覆盖已有文件）"""
  try:
    resp = session.get(url, timeout=20)
    if resp.status_code == 200 and len(resp.content) > 0:
      with open(save_path, "wb") as f:
        f.write(resp.content)
      return True
    else:
      print(f"    [下载失败] HTTP状态码: {resp.status_code} ({url})")
      return False
  except Exception as e:
    print(f"    [下载异常] {e}")
    return False


def download_both_covers(
    base_artwork_url, stem_name, thumb_dir, hq_dir, session, overwrite=False
):
  """下载 1280x1280 与 9999x9999 双规格封面，返回 (ok_1280, ok_9999)"""
  action_word = "覆盖" if overwrite else "保存"
  url_1280 = f"{base_artwork_url}/1280x1280bb-90.jpg"
  url_9999 = f"{base_artwork_url}/9999x9999bb-100.jpg"

  save_path_1280 = thumb_dir / f"{stem_name}.jpg"
  save_path_9999 = hq_dir / f"{stem_name}.jpg"

  print("  -> 正在下载 1280x1280bb-90.jpg ...")
  ok_1280 = download_image(url_1280, save_path_1280, session)
  if ok_1280:
    print(f"     [成功] 已{action_word}至: {save_path_1280}")

  print("  -> 正在下载 9999x9999bb-100.jpg ...")
  ok_9999 = download_image(url_9999, save_path_9999, session)
  if ok_9999:
    print(f"     [成功] 已{action_word}至: {save_path_9999}")

  return ok_1280, ok_9999


def export_failed_list(failed_records, report_path):
  """将失败的音频文件名及失败原因导出到目标文件夹旁的文本文件"""
  try:
    seen = {}
    for filename, reason in failed_records:
      if filename not in seen:
        seen[filename] = reason

    with open(report_path, "w", encoding="utf-8") as f:
      for filename, reason in seen.items():
        f.write(f"{filename} | {reason}\n")

    print(f"[状态] 失败清单已导出 ({len(seen)} 项): {report_path}")
    return True
  except Exception as e:
    print(f"[警告] 导出失败清单文本文件时出错: {e}")
    return False


def run_123_pass(
    pass_label,
    fn_artist,
    fn_title,
    tag_artist,
    tag_title,
    tag_album,
    ignore_version_words,
    session,
    tried_queries,
    collected_candidates,
    collected_scores,
    use_bendodson=False,
):
  """
  执行一轮 1->2->3 阶段匹配（支持 iTunes 接口或 Ben Dodson 接口）；
  记录所有搜索结果及每次评分，返回 best_candidate_or_None
  """

  def prep_text(val):
    if not val:
      return None
    return clean_version_tags(val) if ignore_version_words else val

  def query_candidates(query_text, stage_tag, exp_artist, exp_title, exp_album):
    if use_bendodson:
      cands = search_bendodson_candidates(
          query_text,
          session,
          stage_name=stage_tag,
          expected_artist=exp_artist,
          expected_title=exp_title,
          expected_album=exp_album,
      )
      best_c = max(cands, key=lambda c: c["score"]) if cands else None
      return best_c, cands
    return search_apple_music_candidates(
        query_text,
        session,
        stage_name=stage_tag,
        expected_artist=exp_artist,
        expected_title=exp_title,
        expected_album=exp_album,
    )

  p_fn_artist = prep_text(fn_artist)
  p_fn_title = prep_text(fn_title)
  p_tag_artist = prep_text(tag_artist)
  p_tag_title = prep_text(tag_title)
  p_tag_album = prep_text(tag_album)

  best_overall = None

  def consider_best(cand):
    nonlocal best_overall
    if cand is None:
      return
    if best_overall is None or cand["score"] > best_overall["score"]:
      best_overall = cand

  # 子阶段 1：文件名 (艺人 - 标题)
  if p_fn_artist and p_fn_title:
    q1 = f"{p_fn_artist} {p_fn_title}"
    stage_tag = f"{pass_label}-1 文件名"
    if q1.lower() not in tried_queries:
      tried_queries.add(q1.lower())
      print(f"  -> [{stage_tag}] 艺人='{p_fn_artist}', 标题='{p_fn_title}'")
      best_c, cands = query_candidates(
          q1, stage_tag, p_fn_artist, p_fn_title, p_tag_album
      )
      collected_candidates.extend(cands)
      for c in cands:
        collected_scores.append(c["score"])
      print(
          f"     记录搜索结果 {len(cands)} 条"
          + (f"，最高评分: {best_c['score']}/100" if best_c else "")
      )
      if best_c:
        consider_best(best_c)
        if best_c["score"] >= 85:
          return best_overall
      else:
        print(f"  -> [{stage_tag} 未命中]")
    else:
      print(f"  -> [跳过 {stage_tag}] 查询 '{q1}' 已尝试过。")
  else:
    print(f"  -> [跳过 {pass_label}-1 文件名] 缺少可用的文件名艺人或标题。")

  # 子阶段 2：标签 (艺人 + 标题)
  if p_tag_artist and p_tag_title:
    q2 = f"{p_tag_artist} {p_tag_title}"
    stage_tag = f"{pass_label}-2 标签曲目"
    if q2.lower() not in tried_queries:
      tried_queries.add(q2.lower())
      print(f"  -> [{stage_tag}] 艺人='{p_tag_artist}', 标题='{p_tag_title}'")
      best_c, cands = query_candidates(
          q2, stage_tag, p_tag_artist, p_tag_title, p_tag_album
      )
      collected_candidates.extend(cands)
      for c in cands:
        collected_scores.append(c["score"])
      print(
          f"     记录搜索结果 {len(cands)} 条"
          + (f"，最高评分: {best_c['score']}/100" if best_c else "")
      )
      if best_c:
        consider_best(best_c)
        if best_c["score"] >= 85:
          return best_overall
      else:
        print(f"  -> [{stage_tag} 未命中]")
    else:
      print(f"  -> [跳过 {stage_tag}] 查询 '{q2}' 已尝试过。")
  else:
    print(f"  -> [跳过 {pass_label}-2 标签曲目] 音频标签缺少完整的艺人或标题。")

  # 子阶段 3：艺人 + 标签专辑名（缺艺人则回退文件名艺人；无专辑名则跳过）
  if p_tag_album:
    eff_artist = p_tag_artist if p_tag_artist else p_fn_artist
    artist_src = (
        "ID3标签" if p_tag_artist else ("文件名" if p_fn_artist else "无")
    )
    stage_tag = f"{pass_label}-3 艺人+专辑"
    if eff_artist:
      q3 = f"{eff_artist} {p_tag_album}"
      if q3.lower() not in tried_queries:
        tried_queries.add(q3.lower())
        print(
            f"  -> [{stage_tag}] 艺人='{eff_artist}' (来源:{artist_src}),"
            f" 专辑='{p_tag_album}'"
        )
        best_c, cands = query_candidates(
            q3, stage_tag, eff_artist, (p_tag_title or p_fn_title), p_tag_album
        )
        collected_candidates.extend(cands)
        for c in cands:
          collected_scores.append(c["score"])
        print(
            f"     记录搜索结果 {len(cands)} 条"
            + (f"，最高评分: {best_c['score']}/100" if best_c else "")
        )
        if best_c:
          consider_best(best_c)
          if best_c["score"] >= 85:
            return best_overall
      else:
        print(f"  -> [跳过 {stage_tag}] 查询 '{q3}' 已尝试过。")
    else:
      print(f"  -> [跳过 {stage_tag}] 有专辑名但缺少可用艺名。")
  else:
    print(f"  -> [跳过 {pass_label}-3 艺人+专辑] 音频标签中无专辑名。")

  return best_overall


def run_stages_1_to_5_pass(
    prefix_label,
    fn_artist,
    fn_title,
    tag_artist,
    tag_title,
    tag_album,
    ignore_version_words,
    session,
    tried_queries,
    collected_candidates,
    collected_scores,
    use_bendodson=False,
):
  """按第 1~5 阶段逻辑执行一轮检索，返回 best_candidate_or_None"""
  best_candidate = None

  def update_best(cand):
    nonlocal best_candidate
    if cand is None:
      return
    if best_candidate is None or cand["score"] > best_candidate["score"]:
      best_candidate = cand

  c_123 = run_123_pass(
      pass_label=f"{prefix_label}基础",
      fn_artist=fn_artist,
      fn_title=fn_title,
      tag_artist=tag_artist,
      tag_title=tag_title,
      tag_album=tag_album,
      ignore_version_words=ignore_version_words,
      session=session,
      tried_queries=tried_queries,
      collected_candidates=collected_candidates,
      collected_scores=collected_scores,
      use_bendodson=use_bendodson,
  )
  update_best(c_123)

  source_artist = tag_artist if tag_artist else fn_artist
  cleaned_multi_artist, artist_list = split_multi_artists(source_artist)
  has_multi_artist_sep = len(artist_list) > 1

  # 第 4 阶段：清洗多艺人分隔符后，再按 1/2/3 阶段匹配
  if not best_candidate or best_candidate["score"] < 85:
    if has_multi_artist_sep and cleaned_multi_artist:
      p4_fn_artist = (
          cleaned_multi_artist if (fn_artist and not tag_artist) else fn_artist
      )
      p4_tag_artist = cleaned_multi_artist if tag_artist else None
      print(
          f"  -> [{prefix_label}第4阶段 - 清洗多艺人分隔符] 艺人列表:"
          f" {artist_list} -> '{cleaned_multi_artist}'"
      )
      c_4 = run_123_pass(
          pass_label=f"{prefix_label}第4阶段",
          fn_artist=p4_fn_artist,
          fn_title=fn_title,
          tag_artist=p4_tag_artist,
          tag_title=tag_title,
          tag_album=tag_album,
          ignore_version_words=ignore_version_words,
          session=session,
          tried_queries=tried_queries,
          collected_candidates=collected_candidates,
          collected_scores=collected_scores,
          use_bendodson=use_bendodson,
      )
      update_best(c_4)
    else:
      print(f"  -> [跳过{prefix_label}第4阶段] 未检测到多位艺人分隔特征。")

  # 第 5 阶段：仅在第 4 阶段检测到多位艺人分隔特征且仍未命中高分时执行
  if not best_candidate or best_candidate["score"] < 85:
    if has_multi_artist_sep and artist_list[0]:
      first_artist = artist_list[0]
      p5_fn_artist = (
          first_artist if (fn_artist and not tag_artist) else fn_artist
      )
      p5_tag_artist = first_artist if tag_artist else None
      print(
          f"  -> [{prefix_label}第5阶段 - 仅保留首位艺人] 首位艺人:"
          f" '{first_artist}'"
      )
      c_5 = run_123_pass(
          pass_label=f"{prefix_label}第5阶段",
          fn_artist=p5_fn_artist,
          fn_title=fn_title,
          tag_artist=p5_tag_artist,
          tag_title=tag_title,
          tag_album=tag_album,
          ignore_version_words=ignore_version_words,
          session=session,
          tried_queries=tried_queries,
          collected_candidates=collected_candidates,
          collected_scores=collected_scores,
          use_bendodson=use_bendodson,
      )
      update_best(c_5)
    else:
      print(
          f"  -> [跳过{prefix_label}第5阶段]"
          " 第4阶段未检测到多位艺人分隔特征，无需执行。"
      )

  return best_candidate


def deduplicate_candidates(candidates, limit=10):
  """结合搜索结果去重，最多返回 limit 条"""
  unique = []
  seen_keys = set()
  sorted_cands = sorted(
      candidates, key=lambda c: c.get("score", 0), reverse=True
  )
  for c in sorted_cands:
    key = (
        c["artist"].strip().lower(),
        c["title"].strip().lower(),
        c["album"].strip().lower(),
    )
    if key not in seen_keys:
      seen_keys.add(key)
      unique.append(c)
      if len(unique) >= limit:
        break
  return unique


def prompt_select_from_candidates(dedup_list, stage_title, allow_retry=False):
  """
  展示去重后的候选列表（0-9），始终返回 (action, item_or_None)：
  - 列表为空时返回 ("empty", None)
  - 输入 0-max_idx 时返回 ("select", dedup_list[idx])
  - 输入 s 时返回 ("skip", None)
  - allow_retry=True 且输入 r 时返回 ("retry", None)
  """
  if not dedup_list:
    print(f"  -> [{stage_title}] 未获取到可选择的搜索结果。")
    return ("empty", None)

  print(f"  -> [{stage_title}] 去重后共显示 {len(dedup_list)} 个结果：")
  for idx, item in enumerate(dedup_list):
    print(
        f"     [{idx}] 艺名: {item['artist']} | 歌名: {item['title']} |"
        f" 专辑: {item['album']} (评分: {item['score']}, 来源: {item['stage']})"
    )

  max_idx = len(dedup_list) - 1
  if allow_retry:
    tip = (
        f"  请输入 0-{max_idx} 选择并覆盖封面（输入 'r' 重填关键词；输入 's' 跳过）: "
    )
  else:
    tip = f"  请输入 0-{max_idx} 选择对应结果并覆盖封面（输入 's' 跳过）: "

  while True:
    choice = input(tip).strip().lower()
    if choice == "s":
      print("  -> [跳过] 用户选择跳过此歌曲。")
      return ("skip", None)
    if allow_retry and choice == "r":
      print("  -> [重填] 放弃当前候选列表，返回重新填写搜索关键词。")
      return ("retry", None)
    if re.fullmatch(r"\d", choice):
      idx = int(choice)
      if 0 <= idx <= max_idx:
        return ("select", dedup_list[idx])
    if allow_retry:
      print(
          f"  [提示] 无效输入，请输入 0 到 {max_idx} 之间的数字，或输入 'r' 重填 / 's' 跳过。"
      )
    else:
      print(
          f"  [提示] 无效输入，请输入 0 到 {max_idx} 之间的数字，或输入 's' 跳过。"
      )


def run_stage_6_bendodson_1_to_5(
    record, ignore_version_words, thumb_dir, hq_dir, session
):
  """
  第 6 阶段：使用 Ben Dodson 接口执行第 1~5 阶段匹配（无需询问 Y/N）；
  命中候选后下载/覆盖封面。
  """
  file_path = record["file_path"]
  stem_name = file_path.stem
  print("\n----------------------------------------")
  print(
      "[第6阶段 - Ben Dodson 执行第1~5阶段匹配] 文件:"
      f" {file_path.name} (前5阶段最低评分: {record['score']}/100)"
  )

  stage6_tried = set()
  stage6_scores = []
  best_c = run_stages_1_to_5_pass(
      prefix_label="第6阶段-",
      fn_artist=record["fn_artist"],
      fn_title=record["fn_title"],
      tag_artist=record["tag_artist"],
      tag_title=record["tag_title"],
      tag_album=record["tag_album"],
      ignore_version_words=ignore_version_words,
      session=session,
      tried_queries=stage6_tried,
      collected_candidates=record["candidates"],
      collected_scores=stage6_scores,
      use_bendodson=True,
  )

  if not best_c:
    print("  => [第6阶段未命中] Ben Dodson 第1~5阶段检索无可用结果。")
    return False

  print(
      f"  -> [第6阶段最佳匹配] {best_c['artist']} - {best_c['title']}"
      f" [{best_c['album']}] (评分: {best_c['score']}/100)"
  )
  ok_1280, ok_9999 = download_both_covers(
      best_c["base_url"], stem_name, thumb_dir, hq_dir, session, overwrite=True
  )
  if ok_1280 or ok_9999:
    record["best_candidate"] = best_c
    record["score"] = min(stage6_scores) if stage6_scores else best_c["score"]
    print("  => [第6阶段完成] 已下载并覆盖同名封面。")
    return True

  print("  => [第6阶段失败] 匹配结果的封面下载均失败。")
  return False


def run_stage_7_bendodson(record, thumb_dir, hq_dir, session):
  """
  第 7 阶段（使用 Ben Dodson 接口）：
  - 手动填写搜索关键词
  - 搜索无结果时可直接继续填写新关键词搜索（无需先按 r）
  - 有搜索结果时也可输入 'r' 重新填写关键词搜索
  - 支持输入 's' 跳过这首歌
  - 搜出结果后去重最多显示 10 条，按 0-9 选择并覆盖封面
  """
  stage_name = "第7阶段 - Ben Dodson 接口"
  file_path = record["file_path"]
  stem_name = file_path.stem
  print("\n----------------------------------------")
  print(f"[{stage_name}] 文件: {file_path.name}")

  while True:
    kw = input(
        "  请输入搜索关键词（无结果可直接输入新关键词；'r' 重填；'s' 跳过）: "
    ).strip()

    if kw.lower() == "s":
      print(f"  -> [跳过] 用户在 {stage_name} 选择跳过此歌曲。")
      return False

    if kw.lower() == "r":
      print("  -> [重填] 请重新输入搜索关键词。")
      continue

    if not kw:
      print("  [提示] 关键词不能为空，请输入关键词或输入 's' 跳过。")
      continue

    print(f"  -> 正在使用关键词 '{kw}' 请求 Ben Dodson 接口...")
    cands = search_bendodson_candidates(
        kw,
        session,
        stage_name=stage_name,
        expected_artist=record.get("eff_artist"),
        expected_title=record.get("eff_title"),
        expected_album=record.get("tag_album"),
    )

    record["candidates"].extend(cands)
    if not cands:
      print(
          f"  -> [无搜索结果] 关键词 '{kw}' 在 data.albums 中无返回内容，"
          "请直接输入新的搜索关键词（或输入 's' 跳过此歌）。"
      )
      continue

    dedup_list = deduplicate_candidates(cands, limit=10)
    action, selected = prompt_select_from_candidates(
        dedup_list, f"{stage_name}结果", allow_retry=True
    )
    if action == "retry":
      continue
    if action != "select" or not selected:
      return False

    print(
        f"  -> [已选择] {selected['artist']} - {selected['title']}"
        f" [{selected['album']}]"
    )
    ok_1280, ok_9999 = download_both_covers(
        selected["base_url"],
        stem_name,
        thumb_dir,
        hq_dir,
        session,
        overwrite=True,
    )
    if ok_1280 or ok_9999:
      print(f"  => [{stage_name}完成] 已更新并覆盖同名封面。")
      return True
    print(f"  => [{stage_name}失败] 选中结果的封面下载均失败。")
    return False


def main():
  print("========================================")
  print("   Apple Music 音频封面批量下载工具")
  print("========================================")

  # 1. 指定文件夹
  print("\n[步骤 1/6] 等待指定目标文件夹...")
  raw_input_path = (
      input("请输入音频文件夹路径 (或直接将文件夹拖入此窗口后按回车): ")
      .strip()
      .strip('"')
      .strip("'")
  )

  if not raw_input_path:
    print("[错误] 未输入任何路径！")
    press_any_key_to_exit(1)

  target_dir = Path(raw_input_path).resolve()
  if not target_dir.exists() or not target_dir.is_dir():
    print(f"[错误] 指定的路径不存在或不是一个文件夹: {target_dir}")
    press_any_key_to_exit(1)

  print(f"[状态] 已锁定目标文件夹: {target_dir}")

  # 2. 是否忽略版本/混音字样
  print("\n[步骤 2/6] 配置关键词清洗选项...")
  ignore_version_words = prompt_yes_no(
      "是否忽略 'Extended'、'Radio'、'Instrumental'、'Mix Cut'、'Mixed'"
      " 等相关无关字样后再匹配（注：'Extended Mix' 会被清洗；'Extended"
      " Remix' / 'Extended * Remix' / 'Extended * Mix' 仅清洗 'Extended'）？(Y/N): "
  )
  print(
      "[状态] 关键词清洗开关:"
      f" {'已开启' if ignore_version_words else '已关闭'}"
  )

  # 3. 设定进入第 6 阶段的匹配准确度阈值 (<= 阈值，留空默认 60)
  print("\n[步骤 3/6] 配置低匹配准确度阈值（进入第 6 阶段）...")
  print(
      "  [说明] 填写 0-99 之间的整数；直接回车留空则默认 60。"
      " 歌曲最低评分 <= 阈值时将进入第 6 阶段。"
  )
  low_score_threshold = prompt_threshold_0_99(
      "请输入匹配准确度阈值 (0-99，留空默认 60): ", default=60
  )
  print(
      f"[状态] 低匹配准确度阈值已设为: {low_score_threshold}"
      f" （最低评分 <= {low_score_threshold} 的歌曲将进入第 6 阶段）"
  )

  # 准备输出目录与失败清单文件路径（位于目标文件夹旁，即其父目录下）
  parent_dir = target_dir.parent
  thumb_dir = parent_dir / "thumb"
  hq_dir = thumb_dir / "hq"
  failed_list_path = parent_dir / f"{target_dir.name}_failed_covers.txt"

  try:
    thumb_dir.mkdir(parents=True, exist_ok=True)
    hq_dir.mkdir(parents=True, exist_ok=True)
    print(f"[状态] 标准封面 (1280x1280) 保存目录: {thumb_dir}")
    print(f"[状态] 超清封面 (9999x9999) 保存目录: {hq_dir}")
    print(f"[状态] 失败清单导出路径: {failed_list_path}")
  except Exception as e:
    print(f"[严重错误] 无法创建输出目录，请检查磁盘权限: {e}")
    press_any_key_to_exit(1)

  # 4. 扫描音频文件
  print("\n[步骤 4/6] 正在扫描文件夹内的音频文件...")
  supported_exts = {
      ".mp3",
      ".flac",
      ".m4a",
      ".wav",
      ".ogg",
      ".opus",
      ".aif",
      ".aiff",
      ".wma",
      ".aac",
  }
  audio_files = sorted(
      [
          f
          for f in target_dir.iterdir()
          if f.is_file() and f.suffix.lower() in supported_exts
      ],
      key=lambda p: p.name.lower(),
  )

  total_files = len(audio_files)
  print(f"[状态] 共扫描到 {total_files} 个支持的音频文件。")

  if total_files == 0:
    print("[提示] 文件夹内没有可处理的音频文件。")
    press_any_key_to_exit(0)

  # 5. 第 1~5 阶段匹配与初步下载
  print("\n[步骤 5/6] 开始执行第 1~5 阶段检索与封面下载...")
  session = requests.Session()
  session.headers.update({
      "User-Agent": (
          "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
          " (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
      )
  })

  song_records = []

  for index, file_path in enumerate(audio_files, start=1):
    stem_name = file_path.stem
    print("\n----------------------------------------")
    print(f"[{index}/{total_files}] 正在处理: {file_path.name}")

    tried_queries = set()
    collected_candidates = []
    collected_scores = []

    tag_artist, tag_title, tag_album = read_audio_tags(file_path)
    fn_artist, fn_title = parse_from_filename(stem_name)
    print(
        f"  -> [标签/文件名信息] 标签艺人='{tag_artist or '无'}',"
        f" 标签歌名='{tag_title or '无'}', 标签专辑='{tag_album or '无'}'"
    )

    best_candidate = run_stages_1_to_5_pass(
        prefix_label="",
        fn_artist=fn_artist,
        fn_title=fn_title,
        tag_artist=tag_artist,
        tag_title=tag_title,
        tag_album=tag_album,
        ignore_version_words=ignore_version_words,
        session=session,
        tried_queries=tried_queries,
        collected_candidates=collected_candidates,
        collected_scores=collected_scores,
        use_bendodson=False,
    )

    # 若此前有多次匹配准确度评分，取最低评分
    lowest_score = min(collected_scores) if collected_scores else 0
    highest_score = max(collected_scores) if collected_scores else 0
    print(
        f"  -> [前5阶段评分] 最低评分: {lowest_score}/100"
        f" (最高评分: {highest_score}/100，共记录 {len(collected_candidates)} 条搜索结果)"
    )

    download_ok = False
    fail_reason = None

    if not best_candidate:
      fail_reason = "前5阶段均无搜索结果"
      print(f"  => [初步结果] {fail_reason}")
    else:
      ok_1280, ok_9999 = download_both_covers(
          best_candidate["base_url"],
          stem_name,
          thumb_dir,
          hq_dir,
          session,
          overwrite=False,
      )
      if ok_1280 or ok_9999:
        download_ok = True
      else:
        fail_reason = "1280x1280 与 9999x9999 均下载失败"
        print(f"  => [初步结果] {fail_reason}")

    song_records.append({
        "file_path": file_path,
        "fn_artist": fn_artist,
        "fn_title": fn_title,
        "tag_artist": tag_artist,
        "tag_title": tag_title,
        "tag_album": tag_album,
        "eff_artist": tag_artist or fn_artist,
        "eff_title": tag_title or fn_title,
        "best_candidate": best_candidate,
        "candidates": collected_candidates,
        "score": lowest_score,
        "download_ok": download_ok,
        "fail_reason": fail_reason,
    })

    time.sleep(0.3)

  # 6. 第 6 阶段：使用 Ben Dodson 接口执行第 1~5 阶段匹配（无需询问 Y/N）
  low_score_records = [
      r for r in song_records if r["score"] <= low_score_threshold
  ]
  print("\n========================================")
  print(
      f"[步骤 6/6 - 第6阶段] 最低评分 <= {low_score_threshold} 的歌曲共"
      f" {len(low_score_records)} 首，直接调用 Ben Dodson 接口执行第1~5阶段匹配。"
  )

  for rec in low_score_records:
    stage6_ok = run_stage_6_bendodson_1_to_5(
        rec, ignore_version_words, thumb_dir, hq_dir, session
    )
    if stage6_ok:
      rec["download_ok"] = True
      rec["fail_reason"] = None
    elif not rec["download_ok"] and not rec["fail_reason"]:
      rec["fail_reason"] = "第6阶段未匹配到封面或下载失败"

  # 7. 第 7 阶段：开始前先告知匹配成功与待处理数量；全部成功则跳过
  matched_count = sum(1 for r in song_records if r["download_ok"])
  stage7_targets = [r for r in song_records if not r["download_ok"]]
  print("\n========================================")
  print("[第7阶段 - Ben Dodson Apple Music 接口检索]")
  print(
      f"[状态] 当前共 {total_files} 首歌曲：已有 {matched_count} 首匹配成功，"
      f"仍有 {len(stage7_targets)} 首未匹配成功。"
  )

  if not stage7_targets:
    print("[状态] 所有歌曲均已成功获取封面，自动跳过第 7 阶段。")
  else:
    print(
        "  [提醒] 建议先打开输出封面的文件夹检查当前下载结果："
        f"\n         标准封面目录: {thumb_dir}"
        f"\n         超清封面目录: {hq_dir}"
    )
    run_stage_7 = prompt_yes_no(
        "是否进行第 7 阶段（使用 Ben Dodson 接口手动填写关键词搜索并覆盖封面）？(Y/N): "
    )
    if run_stage_7:
      for rec in stage7_targets:
        stage7_ok = run_stage_7_bendodson(rec, thumb_dir, hq_dir, session)
        if stage7_ok:
          rec["download_ok"] = True
          rec["fail_reason"] = None
        elif not rec["download_ok"]:
          rec["fail_reason"] = "第7阶段跳过或未获取到封面"
    else:
      print("[状态] 已跳过第 7 阶段。")

  # 汇总统计与导出失败清单
  success_count = 0
  fail_count = 0
  failed_records = []

  for rec in song_records:
    if rec["download_ok"]:
      success_count += 1
    else:
      fail_count += 1
      reason = rec["fail_reason"] or (
          "前5阶段均无搜索结果"
          if len(rec["candidates"]) == 0
          else "匹配评分过低或下载失败"
      )
      failed_records.append((rec["file_path"].name, reason))

  print("\n========================================")
  print("全部任务处理完成！")
  print(
      f"总计文件: {total_files} | 成功获取: {success_count} | 失败/跳过:"
      f" {fail_count}"
  )

  if failed_records:
    export_failed_list(failed_records, failed_list_path)
  else:
    print("[状态] 本次无匹配或下载失败的音频文件，无需导出失败清单。")


if __name__ == "__main__":
  try:
    main()
    press_any_key_to_exit(0)
  except KeyboardInterrupt:
    print("\n\n[中断] 用户手动终止了程序运行。")
    press_any_key_to_exit(1)
  except Exception:
    print("\n\n[严重错误] 程序运行期间发生未预料的崩溃：")
    traceback.print_exc()
    press_any_key_to_exit(1)
