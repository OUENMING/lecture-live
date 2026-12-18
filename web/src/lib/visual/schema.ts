// lib/visual/schema.ts —— 一份声明，同时出两样东西：给模型的 JSON Schema（OpenRouter `json_schema` strict）和本地校验。
// 为什么不用 zod：package.json 不加依赖（WEB-GOVERNANCE「写法」）；我们只需要 strict 子集能表达的那几种形状，约 100 行。
// strict 的规矩（OpenAI 式，OpenRouter 照转）：每个对象 additionalProperties:false、全部字段 required；可空写 type:[X,'null']。
// 校验不悄悄改值：越界就报错（调研 §9.3「silent clamp 是反模式」），由调用方决定修复一次还是退文字。

export interface Issue {
	path: string;
	msg: string;
}

export interface Schema<T> {
	readonly json: Record<string, unknown>;
	/** 合法返回值本身（对象会去掉多余键）；不合法往 issues 里记，返回 undefined */
	check(v: unknown, path: string, issues: Issue[]): T | undefined;
}

export type Infer<S> = S extends Schema<infer T> ? T : never;

const bad = (issues: Issue[], path: string, msg: string) => {
	issues.push({ path: path || '$', msg });
	return undefined;
};

export function str(o: { min?: number; max: number }): Schema<string> {
	const min = o.min ?? 1;
	return {
		json: { type: 'string', minLength: min, maxLength: o.max },
		check(v, p, is) {
			if (typeof v !== 'string') return bad(is, p, '应为字符串');
			const t = v.trim();
			if (t.length < min) return bad(is, p, '不能为空');
			if (t.length > o.max) return bad(is, p, `超过 ${o.max} 字`);
			return t;
		}
	};
}

export function num(o: { min: number; max: number; int?: boolean }): Schema<number> {
	return {
		json: { type: o.int ? 'integer' : 'number', minimum: o.min, maximum: o.max },
		check(v, p, is) {
			if (typeof v !== 'number' || !Number.isFinite(v)) return bad(is, p, '应为有限数字');
			if (o.int && !Number.isInteger(v)) return bad(is, p, '应为整数');
			if (v < o.min || v > o.max) return bad(is, p, `超出 [${o.min}, ${o.max}]`);
			return v;
		}
	};
}

export function bool(): Schema<boolean> {
	return {
		json: { type: 'boolean' },
		check: (v, p, is) => (typeof v === 'boolean' ? v : bad(is, p, '应为 true / false'))
	};
}

export function oneOf<const T extends readonly string[]>(values: T): Schema<T[number]> {
	return {
		json: { type: 'string', enum: [...values] },
		check: (v, p, is) => ((values as readonly unknown[]).includes(v) ? (v as T[number]) : bad(is, p, `只能是 ${values.join(' / ')}`))
	};
}

export function arr<T>(item: Schema<T>, o: { min?: number; max: number }): Schema<T[]> {
	const min = o.min ?? 0;
	return {
		json: { type: 'array', items: item.json, minItems: min, maxItems: o.max },
		check(v, p, is) {
			if (!Array.isArray(v)) return bad(is, p, '应为数组');
			if (v.length < min) return bad(is, p, `至少 ${min} 项`);
			if (v.length > o.max) return bad(is, p, `最多 ${o.max} 项`);
			const before = is.length;
			const out = v.map((x, i) => item.check(x, `${p}[${i}]`, is));
			return is.length === before ? (out as T[]) : undefined;
		}
	};
}

export function nullable<T>(inner: Schema<T>): Schema<T | null> {
	const t = inner.json.type;
	const json = t === undefined ? { anyOf: [inner.json, { type: 'null' }] } : { ...inner.json, type: [t, 'null'].flat() };
	return {
		json,
		check: (v, p, is) => (v === null ? null : inner.check(v, p, is))
	};
}

type Shape = Record<string, Schema<unknown>>;
type ObjOf<S extends Shape> = { [K in keyof S]: Infer<S[K]> };

export function obj<S extends Shape>(shape: S): Schema<ObjOf<S>> {
	const keys = Object.keys(shape);
	return {
		json: {
			type: 'object',
			properties: Object.fromEntries(keys.map((k) => [k, shape[k].json])),
			required: keys,
			additionalProperties: false
		},
		check(v, p, is) {
			if (typeof v !== 'object' || v === null || Array.isArray(v)) return bad(is, p, '应为对象');
			const rec = v as Record<string, unknown>;
			const before = is.length;
			for (const k of Object.keys(rec)) if (!(k in shape)) bad(is, `${p}.${k}`, '多余的字段');
			const out: Record<string, unknown> = {};
			for (const k of keys) {
				if (!(k in rec)) {
					bad(is, `${p}.${k}`, '缺字段');
					continue;
				}
				out[k] = shape[k].check(rec[k], `${p}.${k}`, is);
			}
			return is.length === before ? (out as ObjOf<S>) : undefined;
		}
	};
}

/** 多个 kind 之一（Flash 直选时用）：按 `kind` 字段分派，JSON Schema 出 anyOf */
export function byKind<T>(variants: Record<string, Schema<T>>): Schema<T> {
	return {
		json: { anyOf: Object.values(variants).map((s) => s.json) },
		check(v, p, is) {
			const k = (v as { kind?: unknown } | null)?.kind;
			if (typeof k !== 'string' || !(k in variants)) return bad(is, `${p}.kind`, `不认识的 kind：${String(k)}`);
			return variants[k].check(v, p, is);
		}
	};
}
