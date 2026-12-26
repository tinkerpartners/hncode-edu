from reversion import revisions

from judge.models.choices import (
    ACE_THEMES,
    CODE_THEMES,
    TIMEZONE,
)
from judge.models.comment import Comment, CommentLock, CommentVote
from judge.models.contest import (
    Contest,
    ContestMoss,
    ContestParticipation,
    ContestProblem,
    ContestSubmission,
    ContestTag,
    Rating,
    ContestProblemClarification,
    ContestsSummary,
    OfficialContestCategory,
    OfficialContestLocation,
    OfficialContest,
)
from judge.models.interface import (
    BlogPost,
    HomeHeroSection,
    MiscConfig,
    NavigationBar,
    validate_regex,
)
from judge.models.message import PrivateMessage, PrivateMessageThread
from judge.models.problem import (
    LanguageLimit,
    LanguageTemplate,
    License,
    Problem,
    ProblemGroup,
    ProblemTranslation,
    ProblemType,
    Solution,
    ProblemPointsVote,
)
from judge.models.solution_share import SolutionShareLink
from judge.models.ai_key import AIKey
from judge.models.content_widget import ContentWidget
from judge.models.problem_data import (
    CHECKERS,
    CSV_CHECKER_KEYS,
    ProblemData,
    ProblemTestCase,
    ProblemSignatureGrader,
    ProblemValidation,
    ProblemValidationResult,
    ProblemSolutionCode,
    problem_data_storage,
    problem_directory_file,
)
from judge.models.profile import (
    Organization,
    OrganizationRequest,
    Profile,
    Friend,
    OrganizationProfile,
    ProfileInfo,
    OrganizationModerationLog,
    DYNAMIC_EFFECT_CHOICES,
)
from judge.models.code_template import ProfileCodeTemplate
from judge.models.runtime import Judge, Language, RuntimeVersion
from judge.models.submission import (
    SUBMISSION_RESULT,
    Submission,
    SubmissionSource,
    SubmissionTestCase,
    BestSubmission,
)

from judge.models.ticket import Ticket, TicketMessage
from judge.models.pagevote import PageVote, PageVoteVoter
from judge.models.bookmark import BookMark
from judge.models.course import (
    Course,
    CourseRole,
    CourseTag,
    CourseTagOrder,
    CourseLesson,
    CourseLessonProblem,
    CourseContest,
    CourseLessonPrerequisite,
    CourseLessonProgress,
)
from judge.models.quiz_paper import (
    QuizPaperAnswerFile,
    QuizPaperAsset,
    QuizPaperBankItem,
    QuizPaperDelivery,
    QuizPaperExtension,
    QuizPaperJob,
    QuizPaperRegrade,
    QuizPaperDraft,
    QuizPaperSession,
    QuizPaperVersion,
)
from judge.models.quiz import (
    QuizQuestion,
    QuizQuestionType,
    Quiz,
    QuizQuestionAssignment,
    CourseLessonQuiz,
    QuizAttempt,
    QuizAnswer,
    QuizAnswerFile,
    BestQuizAttempt,
)
from judge.models.notification import Notification, NotificationProfile
from judge.models.block import Block
from judge.models.email_change import EmailChangeRequest
from judge.models.problem_attachment import ProblemAttachment
from judge.models.problem_duplicate import (
    ProblemDuplicateCandidate,
    ProblemDuplicateMergeHistory,
    ProblemDuplicateReport,
    ProblemDuplicateReviewHistory,
)
from judge.models.public_request import PublicRequest
from judge.models.problem_review import (
    ProblemReviewRun,
    ProblemReviewCheckResult,
    ProblemReviewSubmissionTag,
)
from judge.models.contest_review import (
    ContestReviewRun,
    ContestReviewCheckResult,
    ContestPublicRequest,
)
from judge.models.contest_strict import ContestViolationLog
from judge.models.code_run import CodeRun
from judge.models.exam_library import (
    ExamDeferredSubmission,
    ExamDivision,
    ExamGroup,
    ExamMockArchive,
    ExamMockSession,
    ExamPaper,
    ExamPaperMark,
    ExamSeries,
    ExamSeriesInterest,
)
from judge.models.standardization import (
    StandardizationBatch,
    ProblemSnapshot,
    StandardizationProposal,
    StandardizationVerification,
    StandardizationDecision,
    StandardizationRescoreJob,
    LLMUsageLedger,
    LLMBatchJob,
    StandardizationPolicy,
    StandardizationAuditSample,
    StandardizationDisposition,
    StandardizationBudgetLock,
    StandardizationReservation,
)

revisions.register(Profile, exclude=["points", "last_access", "ip", "rating"])
revisions.register(Problem, follow=["language_limits"])
revisions.register(LanguageLimit)
revisions.register(LanguageTemplate)
revisions.register(Contest, follow=["contest_problems"])
revisions.register(ContestProblem)
revisions.register(Organization)
revisions.register(BlogPost)
revisions.register(Solution)
revisions.register(Judge, fields=["name", "created", "auth_key", "description"])
revisions.register(Language)
revisions.register(
    Comment, fields=["author", "time", "page", "score", "body", "hidden", "parent"]
)
revisions.register(ProblemTranslation)
revisions.register(ProblemPointsVote)
revisions.register(ContestMoss)
revisions.register(ProblemData)
revisions.register(ProblemTestCase)
revisions.register(ProblemSolutionCode)
revisions.register(ContestParticipation)
revisions.register(Rating)
revisions.register(PageVoteVoter)
revisions.register(Course)
revisions.register(Ticket)
revisions.register(TicketMessage)
revisions.register(QuizQuestion)
revisions.register(Quiz)
revisions.register(QuizQuestionAssignment)
revisions.register(CourseLessonQuiz)
revisions.register(QuizAttempt)
revisions.register(QuizAnswer)
revisions.register(ContentWidget)
del revisions
