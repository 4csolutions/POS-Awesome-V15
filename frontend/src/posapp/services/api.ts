export interface CallOptions {
	freeze?: boolean;
	freeze_message?: string;
	async?: boolean;
	timeoutMs?: number;
	signal?: AbortSignal;
	[key: string]: any;
}

export interface FrappeResponse<T = any> {
	message?: T;
	exc?: string;
	_server_messages?: string;
	request_id?: string;
	server_time?: string;
	[key: string]: any;
}

export interface ApiErrorEnvelope {
	code: string;
	message: string;
	retryable: boolean;
}

export type ApiEnvelope<T = any> =
	| {
			ok: true;
			data: T;
			error: null;
			requestId: string;
			serverTime: string | null;
	  }
	| {
			ok: false;
			data: null;
			error: ApiErrorEnvelope;
			requestId: string;
			serverTime: string | null;
	  };

const DEFAULT_TIMEOUT_MS = 30_000;

export class ApiEnvelopeError<T = any> extends Error {
	envelope: ApiEnvelope<T>;
	code: string;
	retryable: boolean;
	requestId: string;

	constructor(envelope: ApiEnvelope<T>) {
		super(
			envelope.ok
				? "Unexpected API envelope error"
				: envelope.error.message,
		);
		this.name = "ApiEnvelopeError";
		this.envelope = envelope;
		this.code = envelope.ok ? "UNKNOWN" : envelope.error.code;
		this.retryable = envelope.ok ? false : envelope.error.retryable;
		this.requestId = envelope.requestId;
	}
}

export function isApiEnvelopeError(error: unknown): error is ApiEnvelopeError {
	return (
		error instanceof ApiEnvelopeError || Boolean((error as any)?.envelope)
	);
}

export function isApiEnvelope<T = any>(
	value: unknown,
): value is ApiEnvelope<T> {
	return (
		typeof value === "object" &&
		value !== null &&
		typeof (value as any).ok === "boolean" &&
		"requestId" in value
	);
}

export function unwrapApiResult<T>(result: T | ApiEnvelope<T>): T {
	if (!isApiEnvelope<T>(result)) {
		return result;
	}
	if (result.ok) {
		return result.data;
	}
	throw new ApiEnvelopeError<T>(result);
}

function generateRequestId() {
	const random =
		typeof crypto !== "undefined" && "randomUUID" in crypto
			? crypto.randomUUID()
			: `${Date.now()}-${Math.random().toString(16).slice(2)}`;
	return `posa-${random}`;
}

function getServerTime(response: any): string | null {
	return (
		response?.serverTime ||
		response?.server_time ||
		response?.message?.serverTime ||
		response?.message?.server_time ||
		null
	);
}

function extractServerMessage(payload: any): string | null {
	const serverMessages =
		payload?._server_messages || payload?.server_messages;
	if (!serverMessages) {
		return null;
	}

	try {
		const parsed = JSON.parse(serverMessages);
		if (Array.isArray(parsed) && parsed.length) {
			const first = parsed[0];
			if (typeof first === "string") {
				try {
					const messageObject = JSON.parse(first);
					return (
						messageObject.message || messageObject.title || first
					);
				} catch {
					return first;
				}
			}
			return first?.message || String(first);
		}
	} catch {
		return String(serverMessages);
	}

	return null;
}

function normalizeMessage(value: unknown, fallback: string) {
	if (typeof value === "string" && value.trim()) {
		return value.trim();
	}
	if (value instanceof Error && value.message) {
		return value.message;
	}
	return fallback;
}

function classifyBusinessCode(message: string, explicitCode?: string | null) {
	if (explicitCode) {
		return explicitCode;
	}

	const normalized = message.toLowerCase();
	if (
		normalized.includes(
			"document has been modified after you have opened it",
		) ||
		normalized.includes("timestampmismatcherror")
	) {
		return "TIMESTAMP_MISMATCH";
	}
	if (normalized.includes("amount must be negative")) {
		return "RETURN_PAYMENT_AMOUNT_SIGN";
	}
	if (
		normalized.includes("insufficient stock") ||
		normalized.includes('"errors"')
	) {
		return "INSUFFICIENT_STOCK";
	}
	return "BUSINESS_RULE";
}

function isRetryableTransportStatus(status: number | null) {
	return (
		status === null ||
		status === 0 ||
		status === 408 ||
		status === 429 ||
		status >= 500
	);
}

function errorEnvelope<T>(
	requestId: string,
	serverTime: string | null,
	error: ApiErrorEnvelope,
): ApiEnvelope<T> {
	return {
		ok: false,
		data: null,
		error,
		requestId,
		serverTime,
	};
}

function successEnvelope<T>(
	requestId: string,
	serverTime: string | null,
	data: T,
): ApiEnvelope<T> {
	return {
		ok: true,
		data,
		error: null,
		requestId,
		serverTime,
	};
}

function normalizeExistingEnvelope<T>(
	message: any,
	requestId: string,
	response: any,
): ApiEnvelope<T> | null {
	if (
		!message ||
		typeof message !== "object" ||
		typeof message.ok !== "boolean"
	) {
		return null;
	}

	const envelopeRequestId =
		typeof message.requestId === "string"
			? message.requestId
			: typeof message.request_id === "string"
				? message.request_id
				: requestId;
	const serverTime = getServerTime(message) || getServerTime(response);

	if (message.ok) {
		return successEnvelope<T>(envelopeRequestId, serverTime, message.data);
	}

	const rawError = message.error || {};
	return errorEnvelope<T>(envelopeRequestId, serverTime, {
		code: rawError.code || "BUSINESS_RULE",
		message: normalizeMessage(rawError.message, "Request failed"),
		retryable: Boolean(rawError.retryable),
	});
}

function normalizeBusinessFailure<T>(
	response: any,
	requestId: string,
): ApiEnvelope<T> {
	const message = response?.message;
	const rawError = message?.error || response?.error || {};
	const serverMessage =
		extractServerMessage(response) ||
		extractServerMessage(message) ||
		rawError.message ||
		message?.message ||
		response?.exc ||
		"Request failed";
	const resolvedMessage = normalizeMessage(serverMessage, "Request failed");

	return errorEnvelope<T>(requestId, getServerTime(response), {
		code: classifyBusinessCode(
			resolvedMessage,
			rawError.code || response?.error_code,
		),
		message: resolvedMessage,
		retryable: Boolean(rawError.retryable),
	});
}

function stripHtmlTags(value: string): string {
	if (typeof frappe !== "undefined" && typeof (frappe as any)?.utils?.strip_html === "function") {
		return (frappe as any).utils.strip_html(value);
	}
	return value.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

function parseJsonSafe(raw: unknown): any {
	if (!raw) return null;
	if (typeof raw === "object") return raw;
	if (typeof raw !== "string") return null;
	try {
		return JSON.parse(raw);
	} catch {
		return null;
	}
}

function extractFrappePayload(error: any, xhr?: any): any {
	const candidate = error && typeof error === "object" ? error : null;
	const sourceXhr = xhr || candidate?.xhr || candidate;
	const fromXhr =
		sourceXhr?.responseJSON ||
		parseJsonSafe(sourceXhr?.responseText) ||
		null;

	if (fromXhr && typeof fromXhr === "object") {
		return fromXhr;
	}
	if (
		candidate &&
		(candidate._server_messages ||
			candidate.server_messages ||
			candidate.exc ||
			candidate.exc_type ||
			candidate.exception ||
			candidate._error_message)
	) {
		return candidate;
	}
	return null;
}

function extractFrappeExceptionMessage(payload: any): string | null {
	const serverMsg = extractServerMessage(payload);
	if (serverMsg) {
		return stripHtmlTags(serverMsg);
	}
	if (typeof payload?._error_message === "string" && payload._error_message.trim()) {
		return stripHtmlTags(payload._error_message);
	}
	if (typeof payload?.exception === "string" && payload.exception.trim()) {
		const parts = payload.exception.split(":");
		const tail = parts.length > 1 ? parts.slice(1).join(":").trim() : payload.exception.trim();
		return stripHtmlTags(tail);
	}
	return null;
}

function normalizeFrappeFailure<T>(
	error: any,
	requestId: string,
	xhr?: any,
	textStatus?: string,
): ApiEnvelope<T> {
	const payload = extractFrappePayload(error, xhr);
	const status =
		Number(
			error?.status ||
				error?.httpStatus ||
				error?.xhr?.status ||
				xhr?.status ||
				0,
		) || null;
	const excType = String(payload?.exc_type || "").trim();
	const exceptionStr = String(payload?.exception || payload?.exc || "").trim();
	const combinedExc = `${excType} ${exceptionStr}`.toLowerCase();

	// 1. Database deadlock / lock wait / query timeout — server is busy, NOT an internet outage.
	if (
		status === 508 ||
		combinedExc.includes("querydeadlockerror") ||
		combinedExc.includes("querytimeouterror") ||
		combinedExc.includes("deadlock") ||
		combinedExc.includes("record has changed since last read")
	) {
		return errorEnvelope<T>(requestId, getServerTime(payload || error), {
			code: "SERVER_BUSY",
			message:
				extractFrappeExceptionMessage(payload) ||
				"Server was busy due to a concurrent transaction. Please try submitting again.",
			retryable: true,
		});
	}

	// 2. Timestamp mismatch / HTTP 409 conflict — enables duplicate-submission auto-recovery.
	if (
		status === 409 ||
		combinedExc.includes("timestampmismatcherror") ||
		combinedExc.includes("document has been modified")
	) {
		const msg =
			extractFrappeExceptionMessage(payload) ||
			"Document was modified concurrently. Please verify invoice status.";
		return errorEnvelope<T>(requestId, getServerTime(payload || error), {
			code: "TIMESTAMP_MISMATCH",
			message: msg,
			retryable: false,
		});
	}

	// 3. Permission / auth errors (HTTP 403 / 401).
	if (
		status === 403 ||
		status === 401 ||
		combinedExc.includes("permissionerror")
	) {
		const msg =
			extractFrappeExceptionMessage(payload) ||
			(status === 401
				? "Your session has expired. Please log in again."
				: "You do not have permission to submit this invoice.");
		return errorEnvelope<T>(requestId, getServerTime(payload || error), {
			code: status === 401 ? "AUTH_ERROR" : "PERMISSION_ERROR",
			message: msg,
			retryable: false,
		});
	}

	// 4. Frappe HTTP 417 / 400 / 422 / business payload (_server_messages or ValidationError).
	// Frappe's request.js passes parsed JSON with NO .status on HTTP 417, which previously
	// fell into TRANSPORT_ERROR and falsely displayed "Connection problem while submitting invoice".
	const hasFrappeAppPayload = Boolean(
		payload &&
			(payload._server_messages ||
				payload.server_messages ||
				payload._error_message ||
				payload.exc_type ||
				payload.exception ||
				payload.exc),
	);
	if (
		status === 417 ||
		status === 400 ||
		status === 422 ||
		(hasFrappeAppPayload && (!status || status < 500))
	) {
		const extracted =
			extractFrappeExceptionMessage(payload) ||
			normalizeMessage(payload?.message, "Validation error while processing request");
		const code = classifyBusinessCode(extracted, payload?.error_code);
		return errorEnvelope<T>(requestId, getServerTime(payload || error), {
			code: code === "BUSINESS_RULE" && excType.toLowerCase().includes("validation")
				? "VALIDATION_ERROR"
				: code,
			message: extracted,
			retryable: false,
		});
	}

	// 5. Internal server error (HTTP 500) with a Python exception payload — surface real error.
	if (status === 500 || (hasFrappeAppPayload && status && status >= 500)) {
		const extracted =
			extractFrappeExceptionMessage(payload) ||
			"Internal server error while processing invoice. Check Error Log for details.";
		return errorEnvelope<T>(requestId, getServerTime(payload || error), {
			code: "SERVER_ERROR",
			message: extracted,
			retryable: false,
		});
	}

	// 6. Genuine transport / gateway / offline errors (status 0, 408, 429, 502, 503, 504).
	const statusText =
		error?.statusText ||
		error?.xhr?.statusText ||
		xhr?.statusText ||
		(textStatus && textStatus !== "error" ? textStatus : null) ||
		error?.message ||
		error?.responseJSON?.message;
	const message = normalizeMessage(
		statusText,
		status ? `HTTP ${status}` : "Network request failed",
	);

	return errorEnvelope<T>(requestId, getServerTime(error || xhr), {
		code: status ? "HTTP_ERROR" : "TRANSPORT_ERROR",
		message,
		retryable: isRetryableTransportStatus(status),
	});
}

function normalizeTimeoutFailure<T>(requestId: string): ApiEnvelope<T> {
	return errorEnvelope<T>(requestId, null, {
		code: "TIMEOUT",
		message: "Request timed out",
		retryable: true,
	});
}

function normalizeAbortFailure<T>(requestId: string): ApiEnvelope<T> {
	return errorEnvelope<T>(requestId, null, {
		code: "ABORTED",
		message: "Request was cancelled",
		retryable: false,
	});
}

function withoutInternalOptions(options: CallOptions) {
	const { timeoutMs: _timeoutMs, signal: _signal, ...forwarded } = options;
	return forwarded;
}

const api = {
	callEnvelope<T = any>(
		method: string,
		args: Record<string, any> = {},
		options: CallOptions = {},
	): Promise<ApiEnvelope<T>> {
		const requestId = String(args.request_id || generateRequestId());
		const timeoutMs = Math.max(
			1,
			Number(options.timeoutMs || DEFAULT_TIMEOUT_MS),
		);
		const callArgs = {
			...args,
			request_id: requestId,
		};

		return new Promise((resolve) => {
			let settled = false;
			let timeoutHandle: ReturnType<typeof setTimeout> | null = null;
			const handleAbort = () =>
				settle(normalizeAbortFailure<T>(requestId));

			const settle = (envelope: ApiEnvelope<T>) => {
				if (settled) {
					return;
				}
				settled = true;
				if (timeoutHandle) {
					clearTimeout(timeoutHandle);
					timeoutHandle = null;
				}
				options.signal?.removeEventListener("abort", handleAbort);
				resolve(envelope);
			};

			if (options.signal?.aborted) {
				settle(normalizeAbortFailure<T>(requestId));
				return;
			}

			options.signal?.addEventListener("abort", handleAbort, {
				once: true,
			});
			timeoutHandle = setTimeout(() => {
				settle(normalizeTimeoutFailure<T>(requestId));
			}, timeoutMs);

			try {
				let jqxhr: any = null;
				jqxhr = frappe.call({
					method,
					args: callArgs,
					freeze: options.freeze || false,
					freeze_message: options.freeze_message,
					async: options.async !== false,
					...withoutInternalOptions(options),
					callback: (response: FrappeResponse<T>) => {
						const existingEnvelope = normalizeExistingEnvelope<T>(
							response?.message,
							requestId,
							response,
						);
						if (existingEnvelope) {
							settle(existingEnvelope);
							return;
						}

						if (
							response?.exc ||
							(response?.message &&
								(response.message as any).error)
						) {
							settle(
								normalizeBusinessFailure<T>(
									response,
									requestId,
								),
							);
							return;
						}

						settle(
							successEnvelope<T>(
								requestId,
								getServerTime(response),
								response?.message as T,
							),
						);
					},
					error: (error: any) => {
						settle(
							normalizeFrappeFailure<T>(error, requestId, jqxhr),
						);
					},
				});

				// Frappe's request.js exception_handlers (e.g. QueryDeadlockError,
				// QueryTimeoutError) return early without invoking opts.error, which
				// otherwise stalls this Promise until the 30s timeout fires.
				if (jqxhr && typeof jqxhr.fail === "function") {
					jqxhr.fail((xhr: any, textStatus: string) => {
						settle(
							normalizeFrappeFailure<T>(
								xhr,
								requestId,
								xhr,
								textStatus,
							),
						);
					});
				}
			} catch (error) {
				settle(normalizeFrappeFailure<T>(error, requestId));
			}
		});
	},

	async call<T = any>(
		method: string,
		args: Record<string, any> = {},
		options: CallOptions = {},
	): Promise<T> {
		const envelope = await this.callEnvelope<T>(method, args, options);
		if (envelope.ok) {
			return envelope.data;
		}
		throw new ApiEnvelopeError<T>(envelope);
	},

	getDoc<T = any>(doctype: string, name: string): Promise<T> {
		return this.call("frappe.client.get", { doctype, name });
	},

	setValue<T = any>(
		doctype: string,
		name: string,
		fieldname: string | Record<string, any>,
		value?: any,
	): Promise<T> {
		const args: any = { doctype, name };
		if (typeof fieldname === "string") {
			args.fieldname = fieldname;
			args.value = value;
		} else {
			args.values = fieldname;
		}
		return this.call("frappe.client.set_value", args);
	},
};

export default api;
