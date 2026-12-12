// lib/after/export.ts —— 把一节课做成文件交给用户：课后页「下载字幕和翻译」（Markdown，❓ = 上课时标过「没听懂」的句子）和「下载笔记」（HTML）都走这里。
import type { Line, SessionMeta } from '../store';
import { courseLabel } from '../env';
import { mmss, todayIso } from '../time';
import { portableNote } from './note-frame';


/** 文件名主干：「ECON10770-2026-11-19」（上课那天，本地日期）；没起名用 ClassLive */
export function fileBase(meta: SessionMeta | null): string {
	const name = (meta?.course.trim() || 'ClassLive').replace(/[\\/:*?"<>|]/g, '-');
	return `${name}-${meta ? todayIso(meta.started_at) : 'class'}`;
}

export function toMarkdown(meta: SessionMeta | null, lines: Line[], marked: ReadonlySet<number>): string {
	const head = `# ${meta ? courseLabel(meta.course) : ''} 课堂字幕\n\n${meta ? new Date(meta.started_at).toLocaleString('zh-CN') : ''} · ${lines.length} 句\n\n`;
	const body = lines
		.map((l) => `${marked.has(l.seq) ? '❓ ' : ''}**[${mmss(l.t_s)}]** ${l.en}\n\n${l.zh || '（这句没译出）'}\n`)
		.join('\n');
	return head + body;
}

export function saveFile(name: string, text: string, type: string): void {
	const url = URL.createObjectURL(new Blob([text], { type }));
	const a = document.createElement('a');
	a.href = url;
	a.download = name;
	a.click();
	setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** 笔记的名字：「ECON10770 2026-11-19 笔记」（课名按显示名，上课那天本地日期）—— 页内笔记框的标题、下载文件名都用它 */
export function noteTitle(meta: SessionMeta | null): string {
	return `${courseLabel(meta?.course ?? '')} ${meta ? todayIso(meta.started_at) : ''} 笔记`.trim();
}

/** 笔记文件名：noteTitle + .html（文件名里不许的字符换成 -） */
export function noteFileName(meta: SessionMeta | null): string {
	return `${noteTitle(meta).replace(/[\\/:*?"<>|]+/g, '-')}.html`;
}

export function downloadNoteHtml(meta: SessionMeta | null, html: string): void {
	saveFile(noteFileName(meta), portableNote(html), 'text/html;charset=utf-8');
}

export function downloadMarkdown(meta: SessionMeta | null, lines: Line[], marked: ReadonlySet<number>): void {
	saveFile(`${fileBase(meta)}.md`, toMarkdown(meta, lines, marked), 'text/markdown;charset=utf-8');
}
