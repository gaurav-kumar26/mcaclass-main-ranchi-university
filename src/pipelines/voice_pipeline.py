import numpy as np
import io
import json
import streamlit as st

# Cosine similarity on normalized resemblyzer embeddings
VOICE_MATCH_THRESHOLD = 0.62
# Near-tie only: reject when the top two scores are this close. Do not reject a clear winner.
VOICE_RELATIVE_MARGIN = 0.03


@st.cache_resource
def load_voice_encoder():
    import torch
    from resemblyzer import VoiceEncoder

    torch.set_num_threads(1)
    return VoiceEncoder()


def _normalize(vec):
    vec = np.asarray(vec, dtype=np.float64).flatten()
    norm = np.linalg.norm(vec)
    if norm < 1e-9:
        return vec
    return vec / norm


def _parse_voice_embedding(embedding):
    if embedding is None:
        return None
    if isinstance(embedding, str):
        try:
            embedding = json.loads(embedding)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    try:
        arr = np.asarray(embedding, dtype=np.float64).flatten()
    except (TypeError, ValueError):
        return None
    if arr.size != 256 or not np.isfinite(arr).all() or np.linalg.norm(arr) < 1e-6:
        return None
    return arr


def _prepare_profiles(parsed):
    ids = list(parsed)
    if not ids:
        return ids, np.empty((0, 0))
    matrix = np.stack(list(parsed.values())).astype(np.float64, copy=False)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    matrix /= np.where(norms < 1e-9, 1.0, norms)
    return ids, matrix


def has_valid_voice_profile(embedding):
    return _parse_voice_embedding(embedding) is not None


def _embed_wav(encoder, audio):
    from resemblyzer import preprocess_wav

    try:
        wav = preprocess_wav(np.asarray(audio, dtype=np.float32))
        if wav is None or len(wav) < 1600:
            wav = np.asarray(audio, dtype=np.float32).flatten()
        if len(wav) < 1600:
            return None
        return encoder.embed_utterance(wav)
    except Exception:
        try:
            wav = np.asarray(audio, dtype=np.float32).flatten()
            if len(wav) < 1600:
                return None
            return encoder.embed_utterance(wav)
        except Exception:
            return None


def get_voice_embedding(audio_bytes):
    try:
        encoder = load_voice_encoder()
        import librosa
        audio, sr = librosa.load(io.BytesIO(audio_bytes), sr=16000)
        embedding = _embed_wav(encoder, audio)
        if embedding is None:
            st.error('Voice recog error')
            return None
        return embedding.tolist()
    except Exception:
        st.error('Voice recog error')
        return None


def _speech_regions(audio, sr):
    """Non-overlapping speech regions separated by silence."""
    min_len = int(sr * 0.25)
    regions = []

    try:
        import librosa
        intervals = librosa.effects.split(audio, top_db=30)
    except Exception:
        intervals = np.array([[0, len(audio)]]) if len(audio) else np.array([]).reshape(0, 2)

    for start, end in intervals:
        if int(end - start) < min_len:
            continue
        regions.append((int(start), int(end)))

    if not regions and len(audio) >= min_len:
        regions.append((0, len(audio)))
    return regions


def assign_segment_match(
    query_emb,
    parsed,
    threshold=VOICE_MATCH_THRESHOLD,
    relative_margin=VOICE_RELATIVE_MARGIN,
):
    """
    Compare one speech segment to all enrolled voices.
    At most one student wins the segment.
    Runner-up is never marked present, even if above threshold.
    """
    ids, matrix = _prepare_profiles(parsed) if isinstance(parsed, dict) else parsed
    if not ids:
        return None, [], "unmatched"
    scores = matrix @ _normalize(query_emb)
    ranked = list(zip(ids, scores.tolist()))
    ranked.sort(key=lambda item: item[1], reverse=True)

    best_sid, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0

    if best_score < threshold:
        return None, ranked, "unmatched"
    if (best_score - second_score) < relative_margin:
        return None, ranked, "uncertain"
    return best_sid, ranked, "present"


def process_bulk_audio(audio_bytes, candidates_dict, threshold=VOICE_MATCH_THRESHOLD):
    """
    One speaker in a short recording is matched from the full utterance
    (same embedding path as enrollment). Multiple silence-separated utterances
    are matched independently; each is assigned to at most one student.
    """
    try:
        parsed = {}
        for sid, emb in candidates_dict.items():
            vec = _parse_voice_embedding(emb)
            if vec is not None:
                parsed[int(sid)] = vec

        if not parsed:
            return {}, {}

        profiles = _prepare_profiles(parsed)
        student_scores = {sid: 0.0 for sid in parsed}
        decisions = {sid: "absent" for sid in parsed}

        encoder = load_voice_encoder()
        import librosa
        audio, sr = librosa.load(io.BytesIO(audio_bytes), sr=16000)

        if len(audio) < int(sr * 0.2):
            return {}, {}

        regions = _speech_regions(audio, sr)
        query_wavs = []
        if len(regions) <= 1:
            query_wavs.append(audio)
        else:
            for start, end in regions:
                query_wavs.append(audio[start:end])

        embeddings = []
        for wav in query_wavs:
            embedding = _embed_wav(encoder, wav)
            if embedding is not None and np.isfinite(embedding).all():
                embeddings.append(embedding)
        if not embeddings:
            embedding = _embed_wav(encoder, audio)
            if embedding is None or not np.isfinite(embedding).all():
                return {}, {}
            embeddings.append(embedding)

        for query_emb in embeddings:
            winner_id, ranked, decision = assign_segment_match(
                query_emb, profiles, threshold=threshold
            )
            for sid, sim in ranked:
                if sim > student_scores[sid]:
                    student_scores[sid] = sim

            if decision == "present" and winner_id is not None:
                decisions[winner_id] = "present"
            elif decision == "uncertain" and ranked:
                top_sid = ranked[0][0]
                if decisions.get(top_sid) != "present":
                    decisions[top_sid] = "uncertain"

        return student_scores, decisions
    except Exception:
        st.error('Bulk process error')
        return {}, {}


def classify_voice_presence(
    student_scores,
    threshold=VOICE_MATCH_THRESHOLD,
    relative_margin=VOICE_RELATIVE_MARGIN,
    decisions=None,
):
    """Present only the unique best match per recording/segment, never the runner-up."""
    if decisions is not None:
        return {sid: decisions.get(sid) == "present" for sid in student_scores}

    if not student_scores:
        return {}

    ranked = sorted(student_scores.items(), key=lambda item: item[1], reverse=True)
    best_sid, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else 0.0
    presence = {sid: False for sid in student_scores}
    if best_score >= threshold and (best_score - second_score) >= relative_margin:
        presence[best_sid] = True
    return presence
