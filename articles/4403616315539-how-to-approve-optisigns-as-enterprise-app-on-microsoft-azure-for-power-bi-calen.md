# How to approve OptiSigns as Enterprise App on Microsoft Azure (for Power BI, Calendar, etc. access)

Article URL: https://support.optisigns.com/hc/en-us/articles/4403616315539-How-to-approve-OptiSigns-as-Enterprise-App-on-Microsoft-Azure-for-Power-BI-Calendar-etc-access
Keywords: power bi, powerbi

With OptiSigns, you can use Power BI, Microsoft Outlook Calendar, OneDrive app to integrate your Dashboard, calendar or content from your OneDrive on to your digital signage screens.

In this article we will cover:

1) OptiSigns User/Admin: How to send request approval for OptiSigns to access your Power BI, Calendar, etc.

2) Microsoft Azure Admin: How to approve the request.

Let's dive in.

#### **1) OptiSigns User/Admin: How to send request approval for OptiSigns to access your Power BI, Calendar, etc.**

If you are using a work account from your organization, sometimes, your organization's Admin have set security workflow so that apps like OptiSigns will need to be reviewed by your  Microsoft Azure Admin before granting access to your organization resources (like Power BI, Calendar, OneDrive).

In OptiSigns, when click Log In with Microsoft account, it will prompt a window like below.

![mceclip1.png](https://support.optisigns.com/hc/article_attachments/4403615938579)

If you click "Request approval", this will send an email to your Microsoft Azure Admin to review and approve.

Please enter something meaningful so that they know who you are and what you want to use OptiSigns for. For example:

*"We are looking to use OptiSigns Digital Signage to display PowerBI KPI Dashboard on big screens TVs in breakroom & common areas. As Digital Signage use case, OptiSigns only read, display assets, OptiSigns will not modify, move, delete objects."*

Then click "Request Approval"

Your admin will be notified by Microsoft Azure automatically, but it's usually a good idea to send them an email as well. **You can send your Admin a link to this article and refer to section #2 below for how to review & approve.**

If some times have past, and the Request Approval Expires (by default it's 30 days, but it could be different based on your organization's settings)

You can repeat this whole process again to send a new request.

#### **2) Microsoft Azure Admin: How to approve the request.**

As Microsoft Azure Admin, you will receive an email when a user request a 3rd party app like OptiSigns to access your organization resources.

You can click "Review request" to review.

![mceclip2.png](https://support.optisigns.com/hc/article_attachments/4403616205715)

Or you can log in to Azure portal -> "Azure Active Directory" -> "Enterprise applications" -> "Admin consent requests".

You will see pending approval request there.

![mceclip5.png](https://support.optisigns.com/hc/article_attachments/4403627418643)

Click "Review permission & consent"

![mceclip6.png](https://support.optisigns.com/hc/article_attachments/4403622874387)

Review the permissions requested by OptiSigns. OptiSigns, as a digital signage application, only reads and displays assets. It will not modify, move, or delete objects. See our [Privacy Policy](https://www.optisigns.com/privacy-policy) for more information.

Click **Accept:**

![mceclip7.png](https://support.optisigns.com/hc/article_attachments/4403627456531)

---
