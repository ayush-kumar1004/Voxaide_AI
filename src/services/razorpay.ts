import { apiBaseUrl, apiFetch, resolveWorkspace } from "./api";

export interface RazorpayPaymentOptions {
  planId: string;
  planName: string;
  amount: number; // In main currency unit (e.g. 2499 for INR or 29 for USD)
  currency: "INR" | "USD";
  customerEmail?: string;
  customerName?: string;
  customerPhone?: string;
  onSuccess: (paymentResult: { paymentId: string; orderId: string; planId: string }) => void;
  onFailure: (error: unknown) => void;
}

export const loadRazorpayScript = (): Promise<boolean> => {
  return new Promise((resolve) => {
    if (document.getElementById("razorpay-sdk")) {
      resolve(true);
      return;
    }
    const script = document.createElement("script");
    script.id = "razorpay-sdk";
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.async = true;
    script.onload = () => resolve(true);
    script.onerror = () => resolve(false);
    document.body.appendChild(script);
  });
};

type Receipt = { razorpay_payment_id: string; razorpay_order_id: string; razorpay_signature: string };
type Checkout = new (settings: Record<string, unknown>) => { open(): void };

export async function initiateRazorpayCheckout(options: RazorpayPaymentOptions) {
  try {
    const company_id = await resolveWorkspace();
    const post = async (path: string, body: object) => {
      const response = await apiFetch(apiBaseUrl + "/api/billing/razorpay/" + path, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, company_id }),
      });
      if (!response.ok) throw new Error("Payment not confirmed");
      return response.json();
    };
    const order = await post("create-order", { plan_id: options.planId, currency: options.currency });
    if (!await loadRazorpayScript()) throw new Error("Checkout unavailable");
    const { Razorpay } = window as Window & { Razorpay?: Checkout };
    if (!Razorpay) throw new Error("Checkout unavailable");
    new Razorpay({
      key: order.key_id, order_id: order.order_id, amount: order.amount, currency: order.currency,
      name: "VoxAide", description: options.planName,
      prefill: { name: options.customerName, email: options.customerEmail },
      modal: { ondismiss: () => options.onFailure(new Error("Cancelled")) },
      handler: async (receipt: Receipt) => {
        try {
          const result = await post("verify-payment", receipt);
          if (!result.success || result.status !== "active") throw new Error("Unconfirmed payment");
          options.onSuccess({ paymentId: receipt.razorpay_payment_id, orderId: order.order_id, planId: options.planId });
        } catch (error) { options.onFailure(error); }
      },
    }).open();
  } catch (error) { options.onFailure(error); }
}
