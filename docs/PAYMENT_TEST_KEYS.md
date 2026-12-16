# Card checkout: getting payment-provider test keys

Phase 23.4 runs a guarded card checkout. Before it is used on any real site, it has to pass
one run against a real payment provider in **test mode**. Test mode is a sandbox where
nothing is charged.

We use **Razorpay** for this. It is the common gateway on Indian shopping sites, and test
mode works right after sign-up, with no KYC, no website and no bank account.

## What you get and what it is used for

| Item | Looks like | Used for |
|---|---|---|
| Test Key Id | `rzp_test_` followed by letters and digits | the checkout page loads Razorpay's card form in test mode |
| Test Key Secret | a long string, shown **once** | the local test shop creates an "order" for ₹499 that the checkout pays |

Only **test** keys. A key that starts with `rzp_live_` is refused, and the test never runs
with one.

## Step by step

1. **Sign up.**
   1. Open <https://dashboard.razorpay.com/signup> in your own browser.
   2. Sign up with your email or mobile number and set a password. Do the verification code yourself.
   3. When it asks about your business, you can skip it or pick "I'm testing" / "Individual". Test mode does not need any of that.
2. **Switch to Test mode.**
   1. Look at the top bar of the dashboard for the **Test Mode / Live Mode** switch.
   2. Make sure it says **Test Mode**. New accounts usually start there.
3. **Open the API keys page.** Go to **Account & Settings**, then **API Keys** (under "Website and app settings").
4. **Generate the key.**
   1. Click **Generate Key** (on some screens: **Generate Test Key** or **Generate new key**).
   2. A pop-up shows the **Key Id** (`rzp_test_…`) and the **Key Secret**.
   3. Click **Download Key Details**, or copy both.

   The Key Secret is shown only this once. If you lose it, generate a new key.
5. **Put both in a file on this PC. Don't paste them into the chat.**
   1. Create the file `D:\AGI\.live-test\razorpay-test.env`. That folder is git-ignored and is never committed.
   2. Put these two lines in it, with your own values:

      ```
      RAZORPAY_TEST_KEY_ID=rzp_test_xxxxxxxxxxxxxx
      RAZORPAY_TEST_KEY_SECRET=xxxxxxxxxxxxxxxxxxxxxxxx
      ```
   3. Save it, then tell me "keys are in the file".

## What happens next

1. I read the file only into the test run's process. The keys never go into the app, the
   chat or the logs.
2. I start the local test shop on this PC. It opens Razorpay's real checkout (test mode)
   for a ₹499 test order.
3. Your phone shows **"Allow Card checkout?"**. You approve with your fingerprint.
4. The agent fills a Razorpay **test card** from a scratch vault:
   - Success: `4386 2894 0766 0153`, any future expiry, any CVC.
   - Failure: `4100 2800 0000 0009`.

   Your real cards are never used.
5. Razorpay shows its test "bank" page. In test mode that page is a mock with
   Success/Failure (or "any 4–10 digit OTP"), not an SMS from a real bank. The run checks:
   - the amount is read inside Razorpay's own frame;
   - the card is filled across frames;
   - "save card" stays off;
   - the agent stops correctly on the bank page or gets through it.
6. You can watch the result in the Razorpay dashboard under **Transactions → Payments**,
   still in Test Mode. The test payment should show there, with no money moved.

## Afterwards

You can delete the test key at any time: **Account & Settings → API Keys → Regenerate**,
or close the test account. Nothing in Namma keeps it.

Sources:
- [Razorpay: API keys](https://razorpay.com/docs/payments/dashboard/account-settings/api-keys/)
- [Razorpay: test card details](https://razorpay.com/docs/payments/payments/test-card-details)
- [Razorpay: S2S test cards and the mock bank page](https://razorpay.com/docs/payments/payment-gateway/s2s-integration/test-s2s/one-time/cards.md)
