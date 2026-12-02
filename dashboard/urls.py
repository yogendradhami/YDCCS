from django.urls import path, reverse_lazy
from django.contrib.auth import views as auth_views
from security.forms import AdminLockoutAuthenticationForm

from corporate.dashboard_views import (
    corporate_lead_list,
    corporate_lead_detail,
    corporate_lead_update,
)
from attendance.dashboard_views import (
    attendance_log_create,
    attendance_log_delete,
    attendance_log_detail,
    attendance_log_edit,
)
from gallery.views import gallery_upload_batch
from .testimonial_views import (
    add_testimonial_videos,
    delete_testimonial_video,
    edit_testimonial_video,
    testimonial_video_list,
)

from .views import (
    activity_log_list,
    add_booking,
    add_customer,
    add_employee,
    add_equipment,
    add_gallery_item,
    add_maintenance,
    add_purchase_order,
    add_review,
    add_supplier,
    add_supply,
    add_vehicle,
    ai_quote_estimator,
    attendance_report,
    booking_calendar,
    booking_list,
    business_forecasting_centre,
    business_health,
    business_intelligence,
    business_kpis,
    campaign_center,
    campaign_performance,
    campaign_preview,
    company_settings,
    convert_quote_to_booking,
    create_invoice_from_booking,
    customer_360,
    customer_analytics,
    customer_behaviour,
    customer_list,
    customer_loyalty,
    customer_profile_360,
    customer_value_dashboard,
    dashboard_home,
    careers_list,
    career_detail,
    download_resume,
    preview_resume,
    delete_booking,
    delete_customer,
    delete_employee,
    delete_equipment,
    delete_gallery_item,
    delete_review,
    delete_quote_request,
    edit_booking,
    edit_customer,
    edit_employee,
    edit_equipment,
    edit_gallery_item,
    edit_review,
    edit_supplier,
    edit_supply,
    edit_vehicle,
    email_business_report,
    email_center,
    email_employee_performance_report,
    email_log_list,
    employee_attendance_analytics,
    employee_bonuses,
    employee_kpi_dashboard,
    employee_list,
    employee_performance,
    employee_performance_centre,
    employee_performance_detail,
    employee_schedule,
    equipment_list,
    executive_bi_dashboard,
    executive_dashboard,
    export_business_report,
    export_employee_performance_pdf,
    export_quotes_csv,
    finance_trends,
    financial_dashboard,
    gallery_list,
    gst_report,
    goods_received,
    inventory_transaction_action,
    inventory_transactions,
    job_profitability_dashboard,
    lead_list,
    maintenance_list,
    operations_command_centre,
    operations_automation,
    operations_automation_history,
    run_operations_automation_now,
    owner_alert_centre,
    faq_question_list,
    faq_question_reply,
    owner_command_centre,
    profit_loss_dashboard,
    property_damage_report_list,
    property_damage_report_conversation,
    property_damage_report_reply,
    property_damage_report_set_status,
    purchase_orders,
    quote_conversion_analytics,
    quote_followup_centre,
    receive_purchase_order,
    record_goods_receipt,
    reminder_centre,
    review_analytics,
    review_list,
    review_requests,
    send_booking_reminder,
    send_customer_followup,
    send_inactive_campaign,
    send_invoice_reminder,
    send_quote_followup,
    send_quote_followup_email,
    send_review_campaign,
    send_review_request,
    send_vip_campaign,
    service_performance_dashboard,
    supply_request_approve,
    supply_request_detail,
    supply_request_issue,
    supply_request_management,
    supply_request_reject,
    staff_schedule_dashboard,
    supplier_list,
    supplies_list,
    update_booking_quick_status,
    update_quote_status,
    vehicle_list,
    vip_campaigns,
    dashboard_newsletter_subscribe,
    newsletter_subscriber_detail,
    edit_newsletter_subscriber,
    delete_newsletter_subscriber,
    campaign_history_detail,
    edit_campaign_history,
    delete_campaign_history,
)


urlpatterns = [
    # =========================================================
    # AUTHENTICATION
    # =========================================================

    path(
        "dashboard/login/",
        auth_views.LoginView.as_view(
            template_name="dashboard/auth/dashboard_login.html",
            authentication_form=AdminLockoutAuthenticationForm,
            extra_context={"next": "/dashboard/"},
        ),
        name="dashboard_login",
    ),

    path(
        "dashboard/logout/",
        auth_views.LogoutView.as_view(
            next_page=reverse_lazy("dashboard_login")
        ),
        name="dashboard_logout",
    ),

    # =========================================================
    # DASHBOARD HOME
    # =========================================================

    path(
        "dashboard/",
        dashboard_home,
        name="dashboard_home",
    ),

    # =========================================================
    # CAREERS
    # =========================================================

    path(
        "dashboard/careers/",
        careers_list,
        name="careers_list",
    ),

    path(
        "dashboard/careers/<int:application_id>/",
        career_detail,
        name="career_detail",
    ),

    path(
        "dashboard/careers/<int:application_id>/resume/",
        download_resume,
        name="career_resume_download",
    ),

    path(
        "dashboard/careers/<int:application_id>/resume/preview/",
        preview_resume,
        name="career_resume_preview",
    ),

    # =========================================================
    # SETTINGS
    # =========================================================

    path(
        "dashboard/settings/",
        company_settings,
        name="company_settings",
    ),

    # =========================================================
    # LEADS
    # =========================================================

    path(
        "dashboard/leads/",
        lead_list,
        name="lead_list",
    ),

    path(
        "dashboard/update-status/<int:quote_id>/",
        update_quote_status,
        name="update_quote_status",
    ),
    path(
        "dashboard/leads/<int:quote_id>/delete/",
        delete_quote_request,
        name="delete_quote_request",
    ),

    # =========================================================
    # CORPORATE B2B LEADS
    # =========================================================

    path(
        "dashboard/corporate-leads/",
        corporate_lead_list,
        name="corporate_lead_list",
    ),

    path(
        "dashboard/corporate-leads/<int:lead_id>/",
        corporate_lead_detail,
        name="corporate_lead_detail",
    ),

    path(
        "dashboard/corporate-leads/<int:lead_id>/update/",
        corporate_lead_update,
        name="corporate_lead_update",
    ),

    # =========================================================
    # CUSTOMERS
    # =========================================================

    path(
        "dashboard/customers/",
        customer_list,
        name="customer_list",
    ),

    path(
        "dashboard/customers/add/",
        add_customer,
        name="add_customer",
    ),

    path(
        "dashboard/customers/<int:customer_id>/edit/",
        edit_customer,
        name="edit_customer",
    ),

    path(
        "dashboard/customers/<int:customer_id>/delete/",
        delete_customer,
        name="delete_customer",
    ),

    path(
        "dashboard/customer/<int:customer_id>/",
        customer_profile_360,
        name="customer_profile_360",
    ),

    path(
        "dashboard/customer-360/<int:customer_id>/",
        customer_360,
        name="customer_360",
    ),

    path(
        "dashboard/customer/<int:customer_id>/followup/",
        send_customer_followup,
        name="send_customer_followup",
    ),

    # =========================================================
    # BOOKINGS
    # =========================================================

    path(
        "dashboard/bookings/",
        booking_list,
        name="booking_list",
    ),

    path(
        "dashboard/bookings/add/",
        add_booking,
        name="add_booking",
    ),

    path(
        "dashboard/bookings/<int:booking_id>/edit/",
        edit_booking,
        name="edit_booking",
    ),

    path(
        "dashboard/bookings/<int:booking_id>/delete/",
        delete_booking,
        name="delete_booking",
    ),

    path(
        "dashboard/bookings/<int:booking_id>/quick-status/<str:new_status>/",
        update_booking_quick_status,
        name="update_booking_quick_status",
    ),

    path(
        "dashboard/bookings/<int:booking_id>/create-invoice/",
        create_invoice_from_booking,
        name="create_invoice_from_booking",
    ),

    path(
        "dashboard/calendar/",
        booking_calendar,
        name="booking_calendar",
    ),

    # =========================================================
    # EMPLOYEES
    # =========================================================

    path(
        "dashboard/employees/",
        employee_list,
        name="employee_list",
    ),

    path(
        "dashboard/employees/add/",
        add_employee,
        name="add_employee",
    ),

    path(
        "dashboard/employees/<int:employee_id>/edit/",
        edit_employee,
        name="edit_employee",
    ),

    path(
        "dashboard/employees/<int:employee_id>/delete/",
        delete_employee,
        name="delete_employee",
    ),

    # =========================================================
    # GALLERY
    # =========================================================

    path(
        "dashboard/gallery/",
        gallery_list,
        name="gallery_list",
    ),

    path(
        "dashboard/property-damage-reports/",
        property_damage_report_list,
        name="property_damage_report_list",
    ),
    path(
        "dashboard/property-damage-reports/<int:report_id>/reply/",
        property_damage_report_reply,
        name="property_damage_report_reply",
    ),
    path(
        "dashboard/property-damage-reports/<int:report_id>/conversation/",
        property_damage_report_conversation,
        name="property_damage_report_conversation",
    ),
    path(
        "dashboard/property-damage-reports/<int:report_id>/status/",
        property_damage_report_set_status,
        name="property_damage_report_set_status",
    ),

    path(
        "dashboard/gallery/add/",
        add_gallery_item,
        name="add_gallery_item",
    ),

    path(
        "dashboard/gallery/<int:item_id>/edit/",
        edit_gallery_item,
        name="edit_gallery_item",
    ),

    path(
        "dashboard/gallery/<int:item_id>/delete/",
        delete_gallery_item,
        name="delete_gallery_item",
    ),
    path(
        "dashboard/gallery/upload-batch/",
        gallery_upload_batch,
        name="gallery_upload_batch",
    ),

    # =========================================================
    # TESTIMONIAL VIDEOS
    # =========================================================
    path(
        "dashboard/testimonials/",
        testimonial_video_list,
        name="testimonial_video_list",
    ),
    path(
        "dashboard/testimonials/add/",
        add_testimonial_videos,
        name="add_testimonial_videos",
    ),
    path(
        "dashboard/testimonials/<int:video_id>/edit/",
        edit_testimonial_video,
        name="edit_testimonial_video",
    ),
    path(
        "dashboard/testimonials/<int:video_id>/delete/",
        delete_testimonial_video,
        name="delete_testimonial_video",
    ),

    # =========================================================
    # REVIEWS
    # =========================================================

    path(
        "dashboard/reviews/",
        review_list,
        name="review_list",
    ),

    path(
        "dashboard/reviews/add/",
        add_review,
        name="add_review",
    ),

    path(
        "dashboard/reviews/<int:review_id>/edit/",
        edit_review,
        name="edit_review",
    ),

    path(
        "dashboard/reviews/<int:review_id>/delete/",
        delete_review,
        name="delete_review",
    ),

    # =========================================================
    # PERFORMANCE / REPORTING
    # =========================================================

    path(
        "dashboard/performance/",
        employee_performance,
        name="employee_performance",
    ),

    path(
        "dashboard/export-quotes/",
        export_quotes_csv,
        name="export_quotes_csv",
    ),

    path(
        "dashboard/attendance/",
        attendance_report,
        name="attendance_report",
    ),
    path(
        "dashboard/attendance/add/",
        attendance_log_create,
        name="attendance_log_create",
    ),
    path(
        "dashboard/attendance/<int:attendance_id>/",
        attendance_log_detail,
        name="attendance_log_detail",
    ),
    path(
        "dashboard/attendance/<int:attendance_id>/edit/",
        attendance_log_edit,
        name="attendance_log_edit",
    ),
    path(
        "dashboard/attendance/<int:attendance_id>/delete/",
        attendance_log_delete,
        name="attendance_log_delete",
    ),

    path(
        "dashboard/activity/",
        activity_log_list,
        name="activity_log_list",
    ),

    # =========================================================
    # BUSINESS INSIGHTS
    # =========================================================

    path(
        "dashboard/business-health/",
        business_health,
        name="business_health",
    ),

    path(
        "dashboard/financials/",
        financial_dashboard,
        name="financial_dashboard",
    ),

    path(
        "dashboard/executive/",
        executive_dashboard,
        name="executive_dashboard",
    ),

    path(
        "dashboard/business-intelligence/",
        business_intelligence,
        name="business_intelligence",
    ),

    path(
        "dashboard/business-kpis/",
        business_kpis,
        name="business_kpis",
    ),

    path(
        "dashboard/profit-loss/",
        profit_loss_dashboard,
        name="profit_loss_dashboard",
    ),

    path(
        "dashboard/finance-trends/",
        finance_trends,
        name="finance_trends",
    ),

    path(
        "dashboard/gst-report/",
        gst_report,
        name="gst_report",
    ),

    path(
        "dashboard/job-profitability/",
        job_profitability_dashboard,
        name="job_profitability_dashboard",
    ),

    path(
        "dashboard/service-performance/",
        service_performance_dashboard,
        name="service_performance_dashboard",
    ),

    path(
        "dashboard/executive-bi/",
        executive_bi_dashboard,
        name="executive_bi_dashboard",
    ),

    # =========================================================
    # EMAIL / COMMUNICATIONS
    # =========================================================

    path(
        "dashboard/email-center/",
        email_center,
        name="email_center",
    ),

    path(
        "dashboard/email-center/invoice/<int:invoice_id>/send/",
        send_invoice_reminder,
        name="send_invoice_reminder",
    ),

    path(
        "dashboard/email-center/booking/<int:booking_id>/send/",
        send_booking_reminder,
        name="send_booking_reminder",
    ),

    path(
        "dashboard/email-center/quote/<int:quote_id>/send/",
        send_quote_followup,
        name="send_quote_followup",
    ),

    path(
        "dashboard/email-logs/",
        email_log_list,
        name="email_log_list",
    ),

    path(
        "dashboard/export-report/",
        export_business_report,
        name="export_business_report",
    ),

    path(
        "dashboard/email-report/",
        email_business_report,
        name="email_business_report",
    ),

    # =========================================================
    # CUSTOMER ANALYTICS
    # =========================================================

    path(
        "dashboard/customer-analytics/",
        customer_analytics,
        name="customer_analytics",
    ),

    path(
        "dashboard/customer-behaviour/",
        customer_behaviour,
        name="customer_behaviour",
    ),

    path(
        "dashboard/customer-loyalty/",
        customer_loyalty,
        name="customer_loyalty",
    ),

    path(
        "dashboard/customer-value/",
        customer_value_dashboard,
        name="customer_value_dashboard",
    ),

    # =========================================================
    # REVIEW REQUESTS
    # =========================================================

    path(
        "dashboard/review-requests/",
        review_requests,
        name="review_requests",
    ),

    path(
        "dashboard/review-requests/send/<int:booking_id>/",
        send_review_request,
        name="send_review_request",
    ),

    path(
        "dashboard/review-analytics/",
        review_analytics,
        name="review_analytics",
    ),

    # =========================================================
    # EMPLOYEE MANAGEMENT
    # =========================================================

    path(
        "dashboard/employee-bonuses/",
        employee_bonuses,
        name="employee_bonuses",
    ),

    path(
        "dashboard/employee-schedule/",
        employee_schedule,
        name="employee_schedule",
    ),

    path(
        "dashboard/employee-performance-centre/",
        employee_performance_centre,
        name="employee_performance_centre",
    ),

    path(
        "dashboard/employee-performance/<int:employee_id>/",
        employee_performance_detail,
        name="employee_performance_detail",
    ),

    path(
        "dashboard/employee-performance/export-pdf/",
        export_employee_performance_pdf,
        name="export_employee_performance_pdf",
    ),

    path(
        "dashboard/employee-performance/email-report/",
        email_employee_performance_report,
        name="email_employee_performance_report",
    ),

    path(
        "dashboard/employee-attendance-analytics/",
        employee_attendance_analytics,
        name="employee_attendance_analytics",
    ),

    path(
        "dashboard/employee-kpi/",
        employee_kpi_dashboard,
        name="employee_kpi_dashboard",
    ),

    path(
        "dashboard/staff-schedule/",
        staff_schedule_dashboard,
        name="staff_schedule_dashboard",
    ),

    # =========================================================
    # MARKETING / CAMPAIGNS
    # =========================================================

    path(
        "dashboard/campaigns/",
        campaign_center,
        name="campaign_center",
    ),

    path(
        "dashboard/campaigns/send-vip/",
        send_vip_campaign,
        name="send_vip_campaign",
    ),

    path(
        "dashboard/campaigns/send-inactive/",
        send_inactive_campaign,
        name="send_inactive_campaign",
    ),

    path(
        "dashboard/campaigns/send-review/",
        send_review_campaign,
        name="send_review_campaign",
    ),

    path(
        "dashboard/campaigns/preview/<str:campaign_type>/",
        campaign_preview,
        name="campaign_preview",
    ),

    path(
        "dashboard/campaign-performance/",
        campaign_performance,
        name="campaign_performance",
    ),

    path(
        "dashboard/campaigns/history/<int:campaign_id>/",
        campaign_history_detail,
        name="campaign_history_detail",
    ),

    path(
        "dashboard/campaigns/history/<int:campaign_id>/edit/",
        edit_campaign_history,
        name="edit_campaign_history",
    ),

    path(
        "dashboard/campaigns/history/<int:campaign_id>/delete/",
        delete_campaign_history,
        name="delete_campaign_history",
    ),

    # =========================================================
    # NEWSLETTER
    # =========================================================

    path(
        "dashboard/newsletter/subscribe/",
        dashboard_newsletter_subscribe,
        name="dashboard_newsletter_subscribe",
    ),

    path(
        "dashboard/newsletter/<int:subscriber_id>/",
        newsletter_subscriber_detail,
        name="newsletter_subscriber_detail",
    ),

    path(
        "dashboard/newsletter/<int:subscriber_id>/edit/",
        edit_newsletter_subscriber,
        name="edit_newsletter_subscriber",
    ),

    path(
        "dashboard/newsletter/<int:subscriber_id>/delete/",
        delete_newsletter_subscriber,
        name="delete_newsletter_subscriber",
    ),

    # =========================================================
    # OPERATIONS / INVENTORY
    # =========================================================

    path(
        "dashboard/equipment/",
        equipment_list,
        name="equipment_list",
    ),
    path(
        "dashboard/supply-requests/",
        supply_request_management,
        name="supply_request_management",
    ),
    path(
        "dashboard/supply-requests/<int:request_id>/",
        supply_request_detail,
        name="supply_request_detail",
    ),
    path(
        "dashboard/supply-requests/<int:request_id>/approve/",
        supply_request_approve,
        name="supply_request_approve",
    ),
    path(
        "dashboard/supply-requests/<int:request_id>/reject/",
        supply_request_reject,
        name="supply_request_reject",
    ),
    path(
        "dashboard/supply-requests/<int:request_id>/issue/",
        supply_request_issue,
        name="supply_request_issue",
    ),
    path(
        "dashboard/inventory-transactions/",
        inventory_transactions,
        name="inventory_transactions",
    ),
    path(
        "dashboard/inventory-transactions/action/",
        inventory_transaction_action,
        name="inventory_transaction_action",
    ),
    path(
        "dashboard/goods-received/",
        goods_received,
        name="goods_received",
    ),
    path(
        "dashboard/goods-received/<int:order_id>/record/",
        record_goods_receipt,
        name="record_goods_receipt",
    ),

    path(
        "dashboard/equipment/add/",
        add_equipment,
        name="add_equipment",
    ),

    path(
        "dashboard/equipment/<int:equipment_id>/edit/",
        edit_equipment,
        name="edit_equipment",
    ),

    path(
        "dashboard/equipment/<int:equipment_id>/delete/",
        delete_equipment,
        name="delete_equipment",
    ),

    path(
        "dashboard/supplies/",
        supplies_list,
        name="supplies_list",
    ),

    path(
        "dashboard/supplies/add/",
        add_supply,
        name="add_supply",
    ),

    path(
        "dashboard/supplies/<int:supply_id>/edit/",
        edit_supply,
        name="edit_supply",
    ),

    path(
        "dashboard/purchase-orders/",
        purchase_orders,
        name="purchase_orders",
    ),

    path(
        "dashboard/purchase-orders/add/",
        add_purchase_order,
        name="add_purchase_order",
    ),

    path(
        "dashboard/purchase-orders/<int:order_id>/receive/",
        receive_purchase_order,
        name="receive_purchase_order",
    ),

    path(
        "dashboard/suppliers/",
        supplier_list,
        name="supplier_list",
    ),

    path(
        "dashboard/suppliers/add/",
        add_supplier,
        name="add_supplier",
    ),

    path(
        "dashboard/suppliers/<int:supplier_id>/edit/",
        edit_supplier,
        name="edit_supplier",
    ),

    path(
        "dashboard/vehicles/",
        vehicle_list,
        name="vehicle_list",
    ),

    path(
        "dashboard/vehicles/add/",
        add_vehicle,
        name="add_vehicle",
    ),

    path(
        "dashboard/vehicles/<int:vehicle_id>/edit/",
        edit_vehicle,
        name="edit_vehicle",
    ),

    path(
        "dashboard/maintenance/",
        maintenance_list,
        name="maintenance_list",
    ),

    path(
        "dashboard/maintenance/add/",
        add_maintenance,
        name="add_maintenance",
    ),

    # =========================================================
    # REMINDERS
    # =========================================================

    path(
        "dashboard/reminders/",
        reminder_centre,
        name="reminder_centre",
    ),

    # =========================================================
    # OPERATIONS COMMAND CENTRE
    # =========================================================

    path(
        "dashboard/operations-centre/",
        operations_command_centre,
        name="operations_command_centre",
    ),
    path(
        "dashboard/operations-automation/",
        operations_automation,
        name="operations_automation",
    ),
    path(
        "dashboard/operations-automation/run/",
        run_operations_automation_now,
        name="run_operations_automation_now",
    ),
    path(
        "dashboard/operations-automation/history/",
        operations_automation_history,
        name="operations_automation_history",
    ),

    # =========================================================
    # OWNER / EXECUTIVE
    # =========================================================

    path(
        "dashboard/owner-command-centre/",
        owner_command_centre,
        name="owner_command_centre",
    ),

    path(
        "dashboard/business-forecasting/",
        business_forecasting_centre,
        name="business_forecasting_centre",
    ),

    path(
        "dashboard/owner-alerts/",
        owner_alert_centre,
        name="owner_alert_centre",
    ),

    path(
        "dashboard/ai-quote-estimator/",
        ai_quote_estimator,
        name="ai_quote_estimator",
    ),

    # =========================================================
    # QUOTE ANALYTICS / FOLLOW-UPS
    # =========================================================

    path(
        "dashboard/quote-conversion-analytics/",
        quote_conversion_analytics,
        name="quote_conversion_analytics",
    ),

    path(
        "dashboard/quote-followups/",
        quote_followup_centre,
        name="quote_followup_centre",
    ),

    path(
        "dashboard/quote-followups/send/<int:quote_id>/",
        send_quote_followup_email,
        name="send_quote_followup_email",
    ),

    path(
        "dashboard/quotes/convert/<int:quote_id>/",
        convert_quote_to_booking,
        name="convert_quote_to_booking",
    ),

    # =========================================================
    # VIP CAMPAIGNS
    # =========================================================

    path(
        "dashboard/vip-campaigns/",
        vip_campaigns,
        name="vip_campaigns",
    ),

    # Keep this as a separate legacy route without
    # duplicating the send_vip_campaign URL name.
    path(
        "dashboard/vip-campaigns/send/",
        send_vip_campaign,
        name="send_vip_campaign_legacy",
    ),

    # =========================================================
    # FAQ
    # =========================================================

    path(
        "dashboard/faq-questions/",
        faq_question_list,
        name="faq_question_list",
    ),

    path(
        "dashboard/faq-questions/<int:question_id>/reply/",
        faq_question_reply,
        name="faq_question_reply",
    ),

]