// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import api from "../src/posapp/services/api";

describe("api envelope handling", () => {
	beforeEach(() => {
		vi.useFakeTimers();
		vi.stubGlobal("frappe", {
			call: vi.fn(),
		});
	});

	afterEach(() => {
		vi.useRealTimers();
		vi.unstubAllGlobals();
		vi.restoreAllMocks();
	});

	it("returns a timeout envelope and passes a request_id", async () => {
		(frappe.call as any).mockImplementation(() => undefined);

		const pending = api.callEnvelope(
			"pos.test.timeout",
			{},
			{ timeoutMs: 10 },
		);
		await vi.advanceTimersByTimeAsync(10);
		const result = await pending;

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "TIMEOUT",
				retryable: true,
			},
		});
		expect(result.requestId).toEqual(expect.stringMatching(/^posa-/));
		expect(frappe.call).toHaveBeenCalledWith(
			expect.objectContaining({
				args: expect.objectContaining({ request_id: result.requestId }),
			}),
		);
	});

	it("normalizes transport errors into retryable envelopes", async () => {
		(frappe.call as any).mockImplementation(({ error }: any) => {
			error({ status: 503, statusText: "Service Unavailable" });
		});

		const result = await api.callEnvelope("pos.test.http_error");

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "HTTP_ERROR",
				message: "Service Unavailable",
				retryable: true,
			},
		});
	});

	it("normalizes business-rule responses into non-retryable envelopes", async () => {
		(frappe.call as any).mockImplementation(({ callback }: any) => {
			callback({
				message: {
					error: {
						code: "VALIDATION_ERROR",
						message: "Customer is required",
					},
				},
			});
		});

		const result = await api.callEnvelope("pos.test.business_error");

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "VALIDATION_ERROR",
				message: "Customer is required",
				retryable: false,
			},
		});
	});

	it("classifies Frappe HTTP 417 validation payload without status as business error, not transport error", async () => {
		(frappe.call as any).mockImplementation(({ error }: any) => {
			error({
				exc_type: "ValidationError",
				_server_messages: JSON.stringify([
					JSON.stringify({ message: "Batch B-001 has expired" }),
				]),
			});
		});

		const result = await api.callEnvelope("pos.test.validation_417");

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "VALIDATION_ERROR",
				message: "Batch B-001 has expired",
				retryable: false,
			},
		});
	});

	it("settles immediately as SERVER_BUSY when QueryDeadlockError skips opts.error and rejects jqXHR", async () => {
		(frappe.call as any).mockImplementation(() => {
			return {
				status: 500,
				responseJSON: {
					exc_type: "QueryDeadlockError",
					exception: "frappe.exceptions.QueryDeadlockError: Deadlock found",
				},
				fail(cb: any) {
					cb(this, "error");
					return this;
				},
			};
		});

		const result = await api.callEnvelope("pos.test.deadlock");

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "SERVER_BUSY",
				retryable: true,
			},
		});
	});

	it("extracts TimestampMismatchError on HTTP 409 so duplicate-submit recovery works", async () => {
		(frappe.call as any).mockImplementation(({ error }: any) => {
			error({
				status: 409,
				responseJSON: {
					exc_type: "TimestampMismatchError",
					_server_messages: JSON.stringify([
						JSON.stringify({
							message: "Document has been modified after you have opened it",
						}),
					]),
				},
			});
		});

		const result = await api.callEnvelope("pos.test.conflict_409");

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "TIMESTAMP_MISMATCH",
				retryable: false,
			},
		});
	});

	it("reads jqXHR responseJSON when Frappe HTTP 500 calls error() with undefined", async () => {
		(frappe.call as any).mockImplementation(({ error }: any) => {
			const xhr = {
				status: 500,
				responseJSON: {
					exc_type: "TypeError",
					exception: "TypeError: unsupported operand type",
				},
				fail() {
					return this;
				},
			};
			setTimeout(() => error(undefined), 0);
			return xhr;
		});

		const pending = api.callEnvelope("pos.test.http_500");
		await vi.advanceTimersByTimeAsync(1);
		const result = await pending;

		expect(result).toMatchObject({
			ok: false,
			error: {
				code: "SERVER_ERROR",
				message: "unsupported operand type",
				retryable: false,
			},
		});
	});
});
