import { afterEach, expect, test, vi } from "vitest";
import { ApiError, createClient, operationPending, pollOperation } from "./client";

afterEach(() => vi.useRealTimers());

const json = (body: unknown, status = 200, reference?: string) => new Response(JSON.stringify(body), {
  status, headers: reference ? { "x-correlation-id": reference } : {},
});

test("encodes operation IDs and sends authorization in a request header", async () => {
  const transport = vi.fn<typeof fetch>().mockResolvedValue(json({ operation_id: "my/id", status: "running" }));
  const api = createClient("fixture-token", transport);
  await expect(api.request("GET /api/v1/operations/{operation_id}", { params: { operation_id: "my/id" } }))
    .resolves.toMatchObject({ status: "running" });
  expect(transport).toHaveBeenCalledWith("/api/v1/operations/my%2Fid", expect.objectContaining({
    redirect: "error", cache: "no-store",
  }));
  const options = transport.mock.calls[0][1];
  expect(new Headers(options?.headers).get("Authorization")).toBe("Bearer fixture-token");
  expect(transport.mock.calls[0][0]).not.toContain("fixture-token");
});

test("adds pagination and leaves public requests unauthenticated", async () => {
  const transport = vi.fn<typeof fetch>().mockResolvedValue(json({ items: [], next_offset: null }));
  const client = createClient(undefined, transport);
  await client.request("GET /api/v1/shelters", { query: { offset: 20, limit: 20 } });
  expect(transport.mock.calls[0][0]).toBe("/api/v1/shelters?offset=20&limit=20");
  expect(new Headers(transport.mock.calls[0][1]?.headers).get("Authorization")).toBe(null);
});

test.each([401, 403, 409, 503])("normalizes API errors and hides raw response details (%s)", async (status) => {
  const transport = vi.fn<typeof fetch>().mockResolvedValue(json({ message: "private detail" }, status, "trace-42"));
  const client = createClient(undefined, transport);
  try {
    await client.request("GET /api/v1/dashboard");
    throw new Error("Expected a failed request");
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status, reference: "trace-42" });
    expect((error as Error).message).not.toContain("private detail");
  }
});

test("reports network and invalid JSON errors", async () => {
  const transport = vi.fn<typeof fetch>().mockRejectedValueOnce(new TypeError("network"))
    .mockResolvedValueOnce(new Response("<html>"));
  const client = createClient(undefined, transport);
  await expect(client.request("GET /api/v1/ready")).rejects.toMatchObject({ status: 0 });
  await expect(client.request("GET /api/v1/ready")).rejects.toMatchObject({ status: 502 });
});

test("polls a durable operation through pending and deferred until it completes", async () => {
  vi.useFakeTimers();
  const transport = vi.fn<typeof fetch>()
    .mockImplementationOnce(async () => json({ operation_id: "plan-2", status: "pending" }))
    .mockImplementationOnce(async () => json({ operation_id: "plan-2", status: "deferred" }))
    .mockImplementationOnce(async () => json({ operation_id: "plan-2", status: "recovery_required" }));
  const onUpdate = vi.fn();
  const onError = vi.fn();
  const stop = pollOperation(createClient(undefined, transport), "plan-2", { onUpdate, onError }, 100);
  await vi.advanceTimersByTimeAsync(500);
  expect(onUpdate.mock.calls.map(([value]) => value.status)).toEqual(["pending", "deferred", "recovery_required"]);
  expect(onError).not.toHaveBeenCalled();
  expect(transport).toHaveBeenCalledTimes(3);
  expect(operationPending("failed")).toBe(false);
  stop();
});

test("backs off after temporary errors and stops on unauthorized", async () => {
  vi.useFakeTimers();
  const transport = vi.fn<typeof fetch>()
    .mockImplementationOnce(async () => json({}, 503))
    .mockImplementationOnce(async () => json({}, 401));
  const onError = vi.fn();
  const stop = pollOperation(createClient(undefined, transport), "plan-2", {
    onUpdate: vi.fn(), onError,
  }, 100);
  await vi.advanceTimersByTimeAsync(120);
  expect(transport).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1000);
  expect(onError.mock.calls.map(([issue]) => issue.status)).toEqual([503, 401]);
  expect(transport).toHaveBeenCalledTimes(2);
  stop();
});

test("cancels an outstanding request when tracking stops", async () => {
  const transport = vi.fn<typeof fetch>().mockImplementation(async () => json({ status: "running" }));
  const onUpdate = vi.fn();
  const stop = pollOperation(createClient(undefined, transport), "plan-2", { onUpdate, onError: vi.fn() });
  stop();
  expect(transport.mock.calls[0][1]?.signal?.aborted).toBe(true);
  await Promise.resolve();
  expect(onUpdate).not.toHaveBeenCalled();
});

