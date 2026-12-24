# Software metering

Compare the licenses you bought with the software that is installed.

## Set it up

1. Open **Deploy → Software Metering**.
2. On **Software catalog**, select **Fill from inventory**. It adds up to 100 products that are installed on at least 2 nodes, in the category *Other*. **Add entry** adds one by hand.
3. On **Normalisation**, select **Add rule** for products whose name differs between nodes, see [below](#combine-different-names).
4. On **Licences**, select **Add licence**. Choose the software and enter what you bought.
5. Check the result on **Overview** and on **True-up report**. **Export CSV** downloads the report.

## License fields

| Field | Meaning |
|---|---|
| Type | Per device, Per user, Site licence, Unlimited, Subscription |
| Licences bought | The number. Empty means unlimited. |
| Cost per licence | In EUR, unless you set another `currency` with the API |
| Vendor, Contract ID | For your records |
| Expires | An expired license no longer counts in **Reclamation** |

The categories of the catalog are Productivity, Development, Security, System, Communication, Browser, Media and Other.

## States

| State | Meaning |
|---|---|
| **Compliant** | Enough licenses |
| **Under-licensed** | More installations than licenses |
| **Over-licensed** | Far more licenses than installations: over 20 % and more than 2 |
| **Untracked** | No license is entered for the product |

## Combine different names

One product can have many names, such as *Google Chrome* and *Google Chrome (x64)*. A rule maps them to one entry of the catalog. Without a rule, only the exact name counts.

| Match | Example |
|---|---|
| **LIKE**, the default. `%` stands for any text. | `Google Chrome%` |
| **Regular expression** | `Microsoft Office.*Professional.*` |
| **Exact** | `7-Zip` |

Select **Test** before you save. It shows up to 50 installed names that match. If several rules match, the priority decides.

## Reclamation

**Reclamation** lists licensed software that nobody used for 90 days. The column *Used* of the true-up report counts the last 90 days.

> [!NOTE]
> The agents do not send usage data yet. The list stays empty until you send it yourself with `POST /api/v1/metering/usage/submit`, which needs `inventory:write`.

## Use the API

The API helps to import many licenses. All requests are in the [API reference](api/reports.md#software-metering).

```bash
API=http://<server>:8080/api/v1/metering
H=(-H "X-API-Key: $KEY" -H "Content-Type: application/json")

# Fill the catalog
curl -X POST "$API/catalog/auto-discover" "${H[@]}"

# Test a rule, then add it
curl -X POST "$API/rules/test" "${H[@]}" -d '{"pattern": "Google Chrome%", "matchType": "like"}'
curl -X POST "$API/rules" "${H[@]}" \
  -d '{"pattern": "Google Chrome%", "matchType": "like", "catalogId": "<catalog_id>"}'

# Add a license
curl -X POST "$API/licenses" "${H[@]}" -d '{"catalogId": "<catalog_id>", "licenseType": "per_device",
  "totalLicenses": 100, "costPerLicense": 25, "vendor": "Example", "contractId": "C-1", "expiresAt": "2027-03-01"}'

# States, report, unused software
curl "$API/compliance" "${H[@]}"
curl "$API/reports/true-up" "${H[@]}"
curl "$API/usage/reclaim" "${H[@]}"
```

## Permissions

| To do this | You need |
|---|---|
| See everything here | `nodes:read` |
| Change the catalog, rules and licenses | `packages:write` |
