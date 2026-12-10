"""Finite State Machine (FSM) states for multi-step Telegram workflows."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AIPDFStates(StatesGroup):
    waiting_pdf_summarize = State()
    waiting_pdf_qa = State()
    qa_chatting = State()
    waiting_pdf_keypoints = State()
    waiting_pdf_entities = State()
    waiting_explain_input = State()
    waiting_multi_pdfs = State()


class ConverterStates(StatesGroup):
    waiting_single_file = State()
    waiting_merge_files = State()
    waiting_split_file = State()
    waiting_split_ranges = State()
    waiting_extract_file = State()
    waiting_extract_pages = State()
    waiting_rotate_file = State()


class OCRStates(StatesGroup):
    waiting_file = State()


class TranslatorStates(StatesGroup):
    waiting_text = State()
    waiting_doc = State()
    waiting_pdf_pages = State()


class GeneratorStates(StatesGroup):
    waiting_details = State()
    waiting_format = State()
