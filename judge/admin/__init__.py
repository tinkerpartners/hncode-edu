from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import User

from judge.admin.comments import CommentAdmin
from judge.admin.contest import (
    ContestAdmin,
    ContestParticipationAdmin,
    ContestTagAdmin,
    ContestsSummaryAdmin,
)
from judge.admin.interface import (
    BlogPostAdmin,
    HomeHeroSectionAdmin,
    LicenseAdmin,
    LogEntryAdmin,
    NavigationBarAdmin,
)
from judge.admin.contest_strict import ContestViolationLogAdmin
from judge.admin.organization import OrganizationAdmin, OrganizationRequestAdmin
from judge.admin.problem import ProblemAdmin, ProblemPointsVoteAdmin
from judge.admin.profile import ProfileAdmin, UserAdmin
from judge.admin.runtime import JudgeAdmin, LanguageAdmin
from judge.admin.submission import SubmissionAdmin
from judge.admin.taxon import (
    ProblemGroupAdmin,
    ProblemTypeAdmin,
    OfficialContestCategoryAdmin,
    OfficialContestLocationAdmin,
)
from judge.admin.ticket import TicketAdmin
from judge.admin.course import (
    CourseAdmin,
    CourseTagAdmin,
    CourseTagOrderAdmin,
    CourseLessonPrerequisiteAdmin,
    CourseLessonProgressAdmin,
)
from judge.admin.quiz import (
    QuizQuestionAdmin,
    QuizAdmin,
    CourseLessonQuizAdmin,
    QuizAttemptAdmin,
    QuizAnswerAdmin,
    QuizAnswerFileAdmin,
    QuizPaperBankItemAdmin,
    QuizPaperVersionAdmin,
    QuizPaperDeliveryAdmin,
)
from judge.models import (
    BlogPost,
    Comment,
    CommentLock,
    Contest,
    ContestParticipation,
    ContestTag,
    ContestViolationLog,
    HomeHeroSection,
    Judge,
    Language,
    License,
    MiscConfig,
    NavigationBar,
    Organization,
    OrganizationRequest,
    Problem,
    ProblemGroup,
    ProblemPointsVote,
    ProblemType,
    Profile,
    Submission,
    Ticket,
    Course,
    CourseTag,
    CourseTagOrder,
    CourseLessonPrerequisite,
    CourseLessonProgress,
    ContestsSummary,
    OfficialContestCategory,
    OfficialContestLocation,
    Quiz,
    QuizQuestion,
    CourseLessonQuiz,
    QuizAttempt,
    QuizAnswer,
    QuizAnswerFile,
    QuizPaperBankItem,
    QuizPaperVersion,
    QuizPaperDelivery,
)

admin.site.register(BlogPost, BlogPostAdmin)
admin.site.register(Comment, CommentAdmin)
admin.site.register(CommentLock)
admin.site.register(Contest, ContestAdmin)
admin.site.register(ContestParticipation, ContestParticipationAdmin)
admin.site.register(ContestTag, ContestTagAdmin)
admin.site.register(ContestViolationLog, ContestViolationLogAdmin)
admin.site.register(HomeHeroSection, HomeHeroSectionAdmin)
admin.site.register(Judge, JudgeAdmin)
admin.site.register(Language, LanguageAdmin)
admin.site.register(License, LicenseAdmin)
admin.site.register(LogEntry, LogEntryAdmin)
admin.site.register(MiscConfig)
admin.site.register(NavigationBar, NavigationBarAdmin)
admin.site.register(Organization, OrganizationAdmin)
admin.site.register(OrganizationRequest, OrganizationRequestAdmin)
admin.site.register(Problem, ProblemAdmin)
admin.site.register(ProblemGroup, ProblemGroupAdmin)
admin.site.register(ProblemPointsVote, ProblemPointsVoteAdmin)
admin.site.register(ProblemType, ProblemTypeAdmin)
admin.site.register(Profile, ProfileAdmin)
admin.site.register(Submission, SubmissionAdmin)
admin.site.register(Ticket, TicketAdmin)
admin.site.register(Course, CourseAdmin)
admin.site.register(CourseTag, CourseTagAdmin)
admin.site.register(CourseTagOrder, CourseTagOrderAdmin)
admin.site.register(CourseLessonPrerequisite, CourseLessonPrerequisiteAdmin)
admin.site.register(CourseLessonProgress, CourseLessonProgressAdmin)
admin.site.unregister(User)
admin.site.register(User, UserAdmin)
admin.site.register(ContestsSummary, ContestsSummaryAdmin)
admin.site.register(OfficialContestCategory, OfficialContestCategoryAdmin)
admin.site.register(OfficialContestLocation, OfficialContestLocationAdmin)
admin.site.register(Quiz, QuizAdmin)
admin.site.register(QuizQuestion, QuizQuestionAdmin)
admin.site.register(CourseLessonQuiz, CourseLessonQuizAdmin)
admin.site.register(QuizAttempt, QuizAttemptAdmin)
admin.site.register(QuizAnswer, QuizAnswerAdmin)
admin.site.register(QuizAnswerFile, QuizAnswerFileAdmin)

from judge.admin.standardization import (  # noqa: E402
    LLMBatchJobAdmin,
    LLMUsageLedgerAdmin,
    ProblemSnapshotAdmin,
    StandardizationBatchAdmin,
    StandardizationDecisionAdmin,
    StandardizationProposalAdmin,
    StandardizationRescoreJobAdmin,
    StandardizationVerificationAdmin,
    StandardizationPolicyAdmin,
    StandardizationAuditSampleAdmin,
    StandardizationDispositionAdmin,
    StandardizationReservationAdmin,
)
from judge.models import (  # noqa: E402
    LLMBatchJob,
    LLMUsageLedger,
    ProblemSnapshot,
    StandardizationBatch,
    StandardizationDecision,
    StandardizationProposal,
    StandardizationRescoreJob,
    StandardizationVerification,
    StandardizationPolicy,
    StandardizationAuditSample,
    StandardizationDisposition,
    StandardizationReservation,
)

admin.site.register(StandardizationBatch, StandardizationBatchAdmin)
admin.site.register(ProblemSnapshot, ProblemSnapshotAdmin)
admin.site.register(StandardizationProposal, StandardizationProposalAdmin)
admin.site.register(StandardizationVerification, StandardizationVerificationAdmin)
admin.site.register(StandardizationDecision, StandardizationDecisionAdmin)
admin.site.register(StandardizationRescoreJob, StandardizationRescoreJobAdmin)
admin.site.register(LLMUsageLedger, LLMUsageLedgerAdmin)
admin.site.register(LLMBatchJob, LLMBatchJobAdmin)
admin.site.register(StandardizationPolicy, StandardizationPolicyAdmin)
admin.site.register(StandardizationAuditSample, StandardizationAuditSampleAdmin)
admin.site.register(StandardizationDisposition, StandardizationDispositionAdmin)
admin.site.register(StandardizationReservation, StandardizationReservationAdmin)

from judge.admin import exam_library  # noqa: E402,F401

admin.site.register(QuizPaperBankItem, QuizPaperBankItemAdmin)
admin.site.register(QuizPaperVersion, QuizPaperVersionAdmin)
admin.site.register(QuizPaperDelivery, QuizPaperDeliveryAdmin)

from judge.admin import solution_share  # noqa: E402,F401
from judge.admin import content_widget  # noqa: E402,F401
from judge.admin import ai_key  # noqa: E402,F401
