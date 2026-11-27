"""Deterministic recognition disagreement checks. No dictionary or auto-correction."""
from __future__ import annotations
import math


def normalize_candidate(candidate):
    return {
        'angle': int(candidate['angle']),
        'variant': str(candidate['variant']),
        'text': str(candidate.get('text') or '').strip(),
        'confidence': float(candidate.get('confidence') or 0.0),
    }


def assess_candidates(candidates, primary_angle, primary_text, primary_rank):
    """Flag differences; never certify text from model self-agreement alone.

    Competing rotations are considered when plausibly scored close to the
    selected original. Comparison with enhanced crop uses the SAME angle.
    """
    reasons = []
    if not primary_text:
        reasons.append('No readable text')
    same_angle = [c for c in candidates if c['angle'] == primary_angle]
    enhanced = [c for c in same_angle if c['variant'] == 'clahe']
    if not enhanced or not enhanced[0]['text']:
        reasons.append('Enhanced-crop check unavailable')
    elif enhanced[0]['text'] != primary_text:
        reasons.append('Original and enhanced readings disagree')
    if len(primary_text) == 1:
        reasons.append('Single-character reading needs visual verification')
    for c in candidates:
        if c['angle'] == primary_angle or c['variant'] != 'original' or not c['text']:
            continue
        score = c['confidence'] * (0.80 + 0.20 * min(len(c['text']), 8) / 8)
        if score >= primary_rank - 0.035 and c['text'] != primary_text:
            reasons.append('Competing orientation gives different text')
            break
    # Even agreement is not proof of ground-truth accuracy.
    return {
        'review_required': bool(reasons),
        'reason': '; '.join(reasons),
        'verification': 'candidate_agreement_only_not_ground_truth',
    }
